"""Derived values: tracked reads, recomputed on set, read like States (docs: concepts/processes.md#members)."""

from decimal import Decimal
import asyncio

import pytest

from tribulnation.engine.process import (
  BaseParams,
  Derived,
  Handle,
  Process,
  RestartPolicy,
  Stale,
  State,
)
from tribulnation.engine.runtime import Key, Runtime, StateUpdate
from tribulnation.engine.runtime.cells import Cell, LocalCell, attempt_cells, unchanged

from conftest import Until

reads: list[object] = []
"""What processes under test observed."""


@pytest.fixture(autouse=True)
def reset():
  reads.clear()


class Collateral(Process[BaseParams]):
  """Free collateral, derived from what's available and reserved."""

  restart = RestartPolicy(on='error', max_attempts=2)
  available = State[Decimal](Decimal(0))
  reserved = State[Decimal](Decimal(0))
  hedged = State[bool](False, ui=False)
  hedge = State[Decimal](Decimal(0), ui=False)

  @Process.derived
  def free(self) -> Decimal:
    return self.available() - self.reserved()

  @Process.derived
  def funded(self) -> bool:
    return self.free() > 0

  @Process.derived(ui=False)
  def exposure(self) -> Decimal:
    return self.hedge() if self.hedged() else self.free()

  @Process.derived(ui=False)
  def checked(self) -> Decimal:
    if self.free() < 0:
      raise ValueError('overdrawn')
    return self.free()

  async def run(self):
    reads.append(('start', self.free(), self.funded()))
    self.available.set(Decimal(10))
    reads.append(('set', self.free(), self.funded()))
    if self.id == 'fails' and len(reads) < 3:
      raise RuntimeError('once')
    await asyncio.Event().wait()


class Borrower(Process[BaseParams]):
  """Requires collateral while it's funded."""

  @Handle.require(Collateral, when=Collateral.funded)
  def collateral(self) -> str:
    return 'main'

  async def run(self):
    reads.append(self.collateral.get(Collateral.free))
    await asyncio.Event().wait()


def cells_of(process: type[Process[BaseParams]]) -> dict[str, Cell[object]]:
  """Fresh attempt cells of `process`."""
  return attempt_cells(
    process.members.states, process=process.__name__, key=Key('p', 'a'), durable={}
  )


def state(cells: dict[str, Cell[object]], name: str) -> LocalCell[object]:
  """A State's cell, typed for `set`."""
  cell = cells[name]
  assert isinstance(cell, LocalCell)
  return cell


def test_derived_is_a_member_listed_with_states():
  assert isinstance(Collateral.free, Derived)
  assert list(Collateral.members.states)[-4:] == [
    'free',
    'funded',
    'exposure',
    'checked',
  ]
  assert (Collateral.free.ui, Collateral.exposure.ui) == (True, False)


def test_async_functions_are_rejected():
  with pytest.raises(TypeError, match='must be synchronous'):

    @Process.derived
    async def free(self: Collateral) -> Decimal:
      return self.available()


def test_conditional_reads_switch_dependencies():
  cells = cells_of(Collateral)
  exposure, free, hedge = cells['exposure'], cells['free'], cells['hedge']
  assert exposure.dependents == {}
  assert exposure in free.dependents and exposure not in hedge.dependents

  state(cells, 'hedged').set(True)
  assert exposure in hedge.dependents and exposure not in free.dependents
  state(cells, 'hedge').set(Decimal(3))
  assert exposure() == 3
  state(cells, 'available').set(Decimal(10))
  assert (exposure(), free()) == (3, 10)


class Diamond(Process[BaseParams]):
  """`both` reads two values derived from `s`; `late` reads `plus` only if `s > 0`."""

  s = State[int](0)

  @Process.derived
  def late(self) -> int:
    return self.s() + (self.plus() if self.s() > 0 else 0)

  @Process.derived
  def left(self) -> int:
    return self.s() + 1

  @Process.derived
  def right(self) -> int:
    return self.s() * 2

  @Process.derived
  def both(self) -> int:
    reads.append('both')
    return self.left() + self.right()

  @Process.derived
  def plus(self) -> int:
    return self.s() + 1


def test_recomputes_once_in_dependency_order_before_notifying():
  cells = cells_of(Diamond)
  s = state(cells, 's')
  seen: list[tuple[object, ...]] = []
  s.listeners.append(
    lambda: seen.append(tuple(cells[n]() for n in ('left', 'right', 'both', 'late')))
  )
  reads.clear()

  s.set(1)
  assert seen == [(2, 2, 4, 3)]
  assert reads == ['both']


def test_an_unchanged_set_recomputes_and_notifies_nothing():
  cells = cells_of(Diamond)
  s = state(cells, 's')
  s.set(1)
  notified: list[str] = []
  for name, cell in cells.items():
    cell.listeners.append(lambda name=name: notified.append(name))
  s.updated_mono -= 5
  dated = s.updated_at, s.updated_mono
  reads.clear()

  s.set(1)

  assert notified == [] and reads == []
  assert (s.updated_at, s.updated_mono) == dated
  assert cells['both'].age() >= 5


def test_a_changed_set_still_recomputes_and_notifies():
  cells = cells_of(Diamond)
  s = state(cells, 's')
  s.set(1)
  notified: list[str] = []
  for name, cell in cells.items():
    cell.listeners.append(lambda name=name: notified.append(name))
  reads.clear()

  s.set(2)

  assert reads == ['both']
  assert notified[0] == 's' and sorted(notified) == sorted(cells)
  assert cells['both']() == 7


def test_an_unchanged_set_after_a_failing_one_is_still_a_no_op():
  cells = cells_of(Collateral)
  state(cells, 'available').set(Decimal(10))
  notified: list[str] = []
  for name, cell in cells.items():
    cell.listeners.append(lambda name=name: notified.append(name))

  with pytest.raises(ValueError, match='overdrawn'):
    state(cells, 'reserved').set(Decimal(20))
  state(cells, 'reserved').set(Decimal(0))  # the restored value

  assert (cells['reserved'](), cells['free'](), cells['checked']()) == (0, 10, 10)
  assert notified == []


@pytest.mark.parametrize(
  ('old', 'new', 'same'),
  [
    (True, True, True),
    (None, None, True),
    (3, 3, True),
    (1.5, 1.5, True),
    ('a', 'a', True),
    (b'a', b'a', True),
    (Decimal('1.0'), Decimal('1.0'), True),
    (Decimal('1.0'), Decimal('1.00'), False),
    (Decimal('sNaN'), Decimal('sNaN'), True),
    (1, True, False),
    (1, 1.0, False),
    (float('nan'), float('nan'), False),
    (False, True, False),
    ((1, 2), (1, 2), False),
    ([1], [1], False),
  ],
)
def test_unchanged_compares_only_equal_scalars_of_one_type(
  old: object, new: object, same: bool
):
  assert unchanged(old, new) is same


def test_the_same_mutable_object_is_a_change():
  value = [1]
  assert not unchanged(value, value)


def test_age_is_the_oldest_dependencys():
  cells = cells_of(Collateral)
  state(cells, 'reserved').updated_mono -= 5
  state(cells, 'available').set(Decimal(10))
  assert cells['free'].age() >= 5
  assert cells['funded'].age() >= 5


def test_a_failing_set_restores_values_and_dependencies():
  cells = cells_of(Collateral)
  state(cells, 'available').set(Decimal(10))
  notified: list[str] = []
  for name, cell in cells.items():
    cell.listeners.append(lambda name=name: notified.append(name))

  with pytest.raises(ValueError, match='overdrawn'):
    state(cells, 'reserved').set(Decimal(20))
  assert (cells['reserved'](), cells['free'](), cells['checked']()) == (0, 10, 10)
  assert cells['checked'] in cells['free'].dependents
  assert notified == []


class Loop(Process[BaseParams]):
  """`a` reads `b` once `on`; `b` always reads `a`."""

  on = State[bool](False)

  @Process.derived
  def a(self) -> int:
    return self.b() if self.on() else 0

  @Process.derived
  def b(self) -> int:
    return self.a() + 1


class SelfLoop(Process[BaseParams]):
  """Reads itself."""

  @Process.derived
  def me(self) -> int:
    return self.me()


def test_cycles_are_detected_when_computed():
  with pytest.raises(RuntimeError, match="'me' reads itself"):
    cells_of(SelfLoop)

  cells = cells_of(Loop)
  with pytest.raises(RuntimeError, match="'a' reads itself"):
    state(cells, 'on').set(True)
  assert (cells['on'](), cells['a'](), cells['b']()) == (False, 0, 1)


class Nosy(Process[BaseParams]):
  """Derived functions that reach past States."""

  count = State[int](0)
  limit = 3

  @Process.derived
  def logs(self) -> int:
    return self.limit if self.count() else 0

  @Process.derived
  def writes(self) -> int:
    if self.count():
      self.count.set(0)
    return 0

  @Process.derived
  def assigns(self) -> int:
    if self.count():
      self.limit = 1
    return 0


@pytest.mark.parametrize(
  ('name', 'message'),
  [
    ('logs', "only read States and Derived values; 'limit' is not one of Nosy's"),
    ('writes', "'count' is read-only in a Derived function"),
    ('assigns', "may not assign 'limit'"),
  ],
)
def test_the_view_exposes_only_states_read_only(name: str, message: str):
  members = {n: Nosy.members.states[n] for n in ('count', name)}
  cells = attempt_cells(members, process='Nosy', key=Key('nosy', 'a'), durable={})
  with pytest.raises(AttributeError, match=message):
    state(cells, 'count').set(1)


@pytest.mark.asyncio
async def test_set_emits_ui_events(runtime: Runtime, until: Until):
  updates: list[StateUpdate] = []
  runtime.events.state_handlers.append(updates.append)

  await runtime.start(Collateral, 'main')
  await until(lambda: len(reads) == 2)

  assert reads == [('start', 0, False), ('set', 10, True)]
  assert [(u.name, u.value) for u in updates] == [
    ('available', 0),
    ('reserved', 0),
    ('free', 0),
    ('funded', False),
    ('available', 10),
    ('free', 10),
    ('funded', True),
  ]


@pytest.mark.asyncio
async def test_resets_from_defaults_every_attempt(runtime: Runtime, until: Until):
  await runtime.start(Collateral, 'fails')
  await until(lambda: len(reads) == 4)

  assert reads == [
    ('start', 0, False),
    ('set', 10, True),
    ('start', 0, False),
    ('set', 10, True),
  ]


@pytest.mark.asyncio
async def test_dependents_read_and_wait_on_derived(runtime: Runtime, until: Until):
  await runtime.start(Borrower, 'b')
  await until(lambda: reads[-1:] == [Decimal(10)])
  borrower = runtime.get(Borrower, 'b')
  assert borrower is not None and borrower.status == 'running'


@pytest.mark.asyncio
async def test_stale_through_a_handle(runtime: Runtime, until: Until):
  class Reader(Borrower):
    async def run(self):
      self.collateral.get(Collateral.free, max_age=1)
      await asyncio.sleep(0.03)
      try:
        self.collateral.get(Collateral.free, max_age=0.02)
      except Stale:
        reads.append('stale')
      await asyncio.Event().wait()

  await runtime.start(Reader, 'r')
  await until(lambda: reads[-1:] == ['stale'])
