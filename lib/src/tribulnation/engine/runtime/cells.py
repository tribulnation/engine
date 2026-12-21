"""Owner-side States and Derived values of one attempt, and watches of them."""

from typing_extensions import Any, Callable, Generic, Mapping, TypeVar, cast
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from functools import partial
import time

import pydantic

from tribulnation.engine.process import Readable, State

from .durable import DurableStates, StateKey, restore
from .streams import LocalInbox
from .task import Key, now

T = TypeVar('T')

reads: 'ContextVar[dict[Cell[Any], None] | None]' = ContextVar(
  'engine_derived_reads', default=None
)
"""Cells read by the Derived function being computed, in read order."""


@dataclass(eq=False)
class Cell(Generic[T]):
  """A State's or Derived value's value for one attempt."""

  value: T
  updated_at: datetime = field(default_factory=now)
  """Wall-clock time of the last change, for display."""
  updated_mono: float = field(default_factory=time.monotonic)
  """Monotonic time of the last change; immune to clock jumps."""
  dependents: 'dict[DerivedCell[Any], None]' = field(default_factory=dict)
  """Derived cells that read this one when last computed, in subscription order."""
  listeners: list[Callable[[], None]] = field(default_factory=list)
  """Called after every change, once dependents are recomputed, e.g. to
  reevaluate dependents' readiness and update the dashboard."""

  def __call__(self) -> T:
    """Current value; a read inside a Derived function makes it a dependency."""
    if (cells := reads.get()) is not None:
      cells[self] = None
    return self.value

  def age(self) -> float:
    """Seconds since the value changed."""
    return time.monotonic() - self.updated_mono

  def assign(self, value: T, /):
    """Store a value, dated now, without recomputing or notifying anyone."""
    self.value = value
    self.updated_at = now()
    self.updated_mono = time.monotonic()

  def notify(self):
    """Call every listener registered before the call; one may remove others."""
    for listener in list(self.listeners):
      listener()


SCALARS = frozenset({bool, int, float, str, bytes, Decimal, type(None)})
"""Immutable types whose `==` is cheap and can't raise, so `set` compares them."""


def unchanged(old: object, new: object, /) -> bool:
  """Whether setting `new` over `old` changes nothing a reader could tell apart.

  Only values of one exact type in `SCALARS` compare: `True` replacing `1`, or
  `1.0` replacing `1`, is a change. Decimals compare by representation, so
  `Decimal('1.00')` replacing `Decimal('1.0')` is a change, and a signaling NaN
  can't raise. A float NaN never equals itself, so it always counts as a change.
  Any other value counts as changed, even the same object: it may have been
  mutated in place, and `==` on it may be costly or raise.
  """
  kind = type(new)
  if kind is not type(old) or kind not in SCALARS:
    return False
  elif isinstance(old, Decimal) and isinstance(new, Decimal):
    return old.compare_total(new) == 0
  else:
    return old == new


@dataclass(eq=False)
class LocalCell(Cell[T]):
  """A State's value for one attempt; every `set` that changes it notifies the runtime."""

  def set(self, value: T, /):
    """Publish a new value: recompute Derived cells, then notify listeners.

    Every Derived cell that read this one, directly or not, is marked stale
    and recomputed in dependency order; one that reads a stale cell
    recomputes it first. Listeners only run once all are recomputed, so none
    sees a mix of old and new values.

    A value `unchanged` from the current one (an equal bool, number, string,
    bytes, Decimal or None) is a no-op: the value, `updated_at` and age stay as
    they are, nothing is recomputed and no listener runs. Since nothing a
    reader, a Derived function or a `when` predicate can observe changed,
    skipping them is safe; `updated_at` and age mean "since the value last
    changed", not "since it was last set". A producer that wants a heartbeat
    publishes a changing value, e.g. a timestamped snapshot or a counter.

    Raises:
      Exception: whatever a Derived function raised, or `RuntimeError` for a
        Derived value that reads itself; every value and dependency is then
        restored, and no listener runs.
    """
    if unchanged(self.value, value):
      return
    derived = downstream(self)
    saved = [
      (cell, cell.value, cell.updated_at, cell.updated_mono)
      for cell in [self, *derived]
    ]
    deps = [(cell, dict(cell.deps)) for cell in derived]
    try:
      self.assign(value)
      for cell in derived:
        cell.stale = True
      for cell in derived:
        cell.refresh()
    except BaseException:
      for cell, old, updated_at, updated_mono in saved:
        cell.value, cell.updated_at, cell.updated_mono = old, updated_at, updated_mono
      for cell, old_deps in deps:
        cell.stale = cell.computing = False
        cell.track(old_deps)
      raise
    self.notify()
    for cell in derived:
      cell.notify()

  def update(self, value: T, /) -> bool:
    """`set(value)` only when it differs (`!=`) from the current value; whether it did."""
    changed = bool(self.value != value)
    if changed:
      self.set(value)
    return changed


@dataclass(eq=False)
class DurableCell(LocalCell[T]):
  """A durable State's value: every `set` that changes it is also stored, until the attempt is released."""

  adapter: pydantic.TypeAdapter[T] = field(kw_only=True)
  """The State's `json_adapter()`."""
  key: StateKey = field(kw_only=True)
  durable: DurableStates = field(kw_only=True)
  released: bool = False
  """Set once the attempt is released (`Runtime.released`): a run that ignored
  its cancellation then only changes the value in memory, so it can't bring
  back a purged value or race the next start's restore."""

  def set(self, value: T, /):
    """Serialize the value, `LocalCell.set` it, then queue storing it; an unchanged value stores nothing.

    The write is queued, not stored, when this returns: `DurableStates` stores
    queued writes in order, shortly after.

    Raises:
      Exception: whatever serializing or `LocalCell.set` (a Derived value)
        raised; nothing is changed or queued then.
    """
    if unchanged(self.value, value):
      return
    raw = self.adapter.dump_json(value).decode()
    super().set(value)
    if not self.released:
      self.durable[self.key] = raw


@dataclass(eq=False)
class DerivedCell(Cell[T]):
  """A Derived value for one attempt, recomputed whenever a cell it read changes.

  Its dependencies are the cells its function read when last computed, so they
  follow conditionals. `updated_at` is when it was last recomputed; its age is
  its oldest dependency's.
  """

  name: str = field(kw_only=True)
  compute: Callable[[], T] = field(kw_only=True)
  deps: 'dict[Cell[Any], None]' = field(default_factory=dict, kw_only=True)
  """Cells read when last computed."""
  stale: bool = field(default=True, kw_only=True)
  """Not computed yet, or a dependency changed since."""
  computing: bool = field(default=False, kw_only=True)

  def __call__(self) -> T:
    """Current value, computed first if stale."""
    self.refresh()
    return super().__call__()

  def age(self) -> float:
    """Seconds since the oldest dependency changed, or since computed without any."""
    if not self.deps:
      return super().age()
    return max(dep.age() for dep in self.deps)

  def refresh(self):
    """Recompute if stale, without notifying anyone.

    Raises:
      RuntimeError: if the value reads itself, directly or through other
        Derived values.
    """
    if self.computing:
      raise self.cycle()
    if not self.stale:
      return
    self.computing = True
    token = reads.set({})
    try:
      value = self.compute()
      deps = reads.get() or {}
    finally:
      reads.reset(token)
      self.computing = False
    self.assign(value)
    self.track(deps)
    self.stale = False

  def track(self, deps: 'dict[Cell[Any], None]', /):
    """Depend on exactly `deps`: subscribe to new ones, unsubscribe from the rest."""
    for dep in self.deps:
      if dep not in deps:
        del dep.dependents[self]
    for dep in deps:
      dep.dependents[self] = None
    self.deps = deps

  def cycle(self) -> RuntimeError:
    """The error for a Derived value that reads itself."""
    return RuntimeError(
      f'Derived value {self.name!r} reads itself, directly or through other '
      'Derived values'
    )


def downstream(cell: Cell[Any], /) -> 'list[DerivedCell[Any]]':
  """Every cell derived from `cell`, directly or not, each after its dependencies."""
  seen: set[DerivedCell[Any]] = set()
  order: list[DerivedCell[Any]] = []

  def visit(dep: Cell[Any]):
    for dependent in dep.dependents:
      if dependent not in seen:
        seen.add(dependent)
        visit(dependent)
        order.append(dependent)

  visit(cell)
  order.reverse()
  return order


@dataclass(frozen=True, eq=False)
class ReadOnlyCell(Generic[T]):
  """A cell as Derived functions see it: read with `()`, no `set()`."""

  cell: Cell[T]
  name: str

  def __call__(self) -> T:
    """Current value; makes the cell a dependency."""
    return self.cell()

  @property
  def updated_at(self) -> datetime:
    """When the value last changed."""
    return self.cell.updated_at

  def __getattr__(self, attr: str) -> Any:
    raise AttributeError(
      f'{self.name!r} is read-only in a Derived function: read it with '
      f'`self.{self.name}()`'
    )


class ReadOnlyView:
  """What Derived functions get as `self`: only the States and Derived values.

  One per attempt. Any other attribute, and any assignment, fails with
  `AttributeError`.
  """

  def __init__(self, process: str, cells: Mapping[str, Cell[Any]], /):
    vars(self).update({'__process': process, '__cells': cells})

  def __getattr__(self, name: str) -> Any:
    """A State's or Derived value's read-only cell, created on first access."""
    process, cells = vars(self)['__process'], vars(self)['__cells']
    if name not in cells:
      raise AttributeError(
        f'Derived functions may only read States and Derived values; '
        f"{name!r} is not one of {process}'s"
      )
    cell = vars(self)[name] = ReadOnlyCell(cells[name], name)
    return cell

  def __setattr__(self, name: str, value: Any):
    raise AttributeError(f'Derived functions may not assign {name!r}')

  def __delattr__(self, name: str):
    raise AttributeError(f'Derived functions may not delete {name!r}')


def attempt_cells(
  members: Mapping[str, Readable[Any, Any]],
  /,
  *,
  process: str,
  key: Key,
  durable: DurableStates,
) -> dict[str, Cell[Any]]:
  """Fresh cells for a process's States and Derived values, by name.

  States start at their defaults, durable ones at their stored values;
  Derived values are then computed from them, through one read-only view of
  the cells.

  Args:
    members: The States and Derived values.
    process: The class name, for errors.
    key: The task.
    durable: Where durable States keep their values.

  Raises:
    Exception: whatever a Derived function raised, or `RuntimeError` for one
      that reads itself.
  """
  cells: dict[str, Cell[Any]] = {}
  view = ReadOnlyView(process, cells)
  for name, member in members.items():
    if isinstance(member, State) and member.durable:
      state_key = (key.process, key.id, name)
      cells[name] = DurableCell[Any](
        restore(member, state_key, durable),
        adapter=member.json_adapter(),
        key=state_key,
        durable=durable,
      )
    elif isinstance(member, State):
      cells[name] = LocalCell[Any](member.default)
    else:
      compute = partial(member.compute, view)
      cells[name] = DerivedCell[Any](cast(Any, None), name=name, compute=compute)
  for cell in cells.values():
    if isinstance(cell, DerivedCell):
      cell.refresh()
  return cells


@dataclass(eq=False)
class LocalWatch(Generic[T]):
  """Latest-only delivery of a cell's values: the current one, then each update.

  A one-slot `'latest'` inbox, refilled with the cell's value on every
  notification, so a slow consumer skips to the newest value. Every
  notification counts, even of a value equal to the previous one, such as a
  Derived value recomputed to the same result; a State `set` that leaves its
  value unchanged notifies nobody (see `LocalCell.set`).
  """

  cell: Cell[T]
  inbox: LocalInbox[T] = field(init=False)

  def __post_init__(self):
    self.inbox = LocalInbox[T].open(1, 'latest')
    self.inbox.push(self.cell.value)
    self.cell.listeners.append(self.changed)

  def changed(self):
    """The cell changed: replace any undelivered value with the new one."""
    self.inbox.push(self.cell.value)

  def stop(self, error: Exception | None = None, /):
    """Stop delivering: end after any undelivered value, failing with `error` if given."""
    if self.changed in self.cell.listeners:
      self.cell.listeners.remove(self.changed)
    if error is None:
      self.inbox.close()
    else:
      self.inbox.fail(error)
