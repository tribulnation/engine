"""Checked handles: a requirement's handle that admits only its declared calls and reads (docs: concepts/requirements.md#declared-uses)."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  AsyncContextManager,
  AsyncIterator,
  Generic,
  Literal,
  Mapping,
  ParamSpec,
  Sequence,
  TypeVar,
  cast,
)
from dataclasses import dataclass, field
from types import MappingProxyType
import asyncio
import logging

from .rpc import RPC
from .state import Readable
from .stream import DEFAULT_OVERFLOW, DEFAULT_QUEUE_SIZE, OverflowPolicy, Stream

if TYPE_CHECKING:
  from .handle import BaseRequirement, Handle
  from .lifecycle import Status
  from .process import Process

P = ParamSpec('P')
T = TypeVar('T')
TargetT = TypeVar('TargetT', bound='Process[Any]')

VIOLATIONS = '_undeclared_uses'
"""Instance attribute holding an attempt's `Violations`."""

logger = logging.getLogger(__name__)


class UndeclaredUse(Exception):
  """A checked handle refused a call or read its requirement doesn't declare (docs: concepts/requirements.md#declared-uses)."""


@dataclass(eq=False)
class Violations:
  """The undeclared uses of one attempt (one process instance): the first ends it."""

  first: UndeclaredUse | None = None
  """The first violation, which the default `run()` raises."""
  seen: asyncio.Event = field(default_factory=asyncio.Event)
  """Set on the first violation."""


def violations(instance: 'Process[Any]', /) -> Violations:
  """The violations recorded on a process instance, created on first use."""
  return vars(instance).setdefault(VIOLATIONS, Violations())


def member_name(member: object, /) -> str:
  """`Router.liquidity` for a member declared on `Router`."""
  owner = getattr(member, 'owner', None)
  name = getattr(member, 'name', None)
  if owner is None or name is None:
    return repr(member)
  return f'{owner.__name__}.{name}'


def task_label(instance: 'Process[Any]', /) -> str:
  """`maker/btc`, or the class name when the instance has no binding (tests)."""
  try:
    return f'{instance.name}/{instance.id}'
  except Exception:
    return type(instance).__name__


class CheckedHandle(Generic[TargetT]):
  """A handle that admits only what its requirement declares in `calls` and `reads`.

  `id`, `status`, `available` and `optional` are always allowed. Each of
  `calls` and `reads` is checked on its own: when the requirement gives it,
  a call is allowed when its RPC's method is a declared one's (so
  `with_timeout` copies pass), and `get`, `watch` and `subscribe` when the
  member object is declared; when it is None, that side isn't checked.
  Anything refused is logged at error on the process's logger, recorded on
  the instance, and raised as `UndeclaredUse`.

  The runtime handle, the requirement and the instance are private slots: no
  public attribute reaches past the check.

  Args:
    handle: The runtime handle.
    requirement: The requirement whose declarations apply.
    instance: The process instance using it, where violations are recorded.
  """

  __slots__ = ('_handle', '_requirement', '_instance')

  def __init__(
    self,
    handle: 'Handle[TargetT]',
    requirement: 'BaseRequirement[Any, TargetT]',
    instance: 'Process[Any]',
  ):
    self._handle = handle
    self._requirement = requirement
    self._instance = instance

  def __repr__(self) -> str:
    requirement = self._requirement
    return f'CheckedHandle({requirement.owner.__name__}.{requirement.name}, {self._handle.id!r})'

  @property
  def id(self) -> str:
    """Target task id."""
    return self._handle.id

  @property
  def status(self) -> 'Status':
    """Target task's lifecycle status."""
    return self._handle.status

  @property
  def available(self) -> bool:
    """Whether the target can be used now (docs: concepts/requirements.md#optional-requirements)."""
    return self._handle.available

  @property
  def optional(self) -> bool:
    """Whether the requirement is optional (docs: concepts/requirements.md#optional-requirements)."""
    return self._handle.optional

  async def call(
    self, method: RPC[TargetT, P, T], /, *args: P.args, **kwargs: P.kwargs
  ) -> T:
    """Call a declared RPC on the target; see `Handle.call`.

    Raises:
      UndeclaredUse: if the requirement gives `calls` and `method` isn't in it.
    """
    calls = self._requirement.calls
    if calls is not None and not any(method.method is c.method for c in calls):
      raise self.refuse('calls', method)
    return await self._handle.call(method, *args, **kwargs)

  def get(self, state: Readable[T, TargetT], /, *, max_age: float | None = None) -> T:
    """Read a declared State or Derived value of the target; see `Handle.get`.

    Raises:
      UndeclaredUse: if the requirement gives `reads` and `state` isn't in it.
    """
    self.check_read(state)
    return self._handle.get(state, max_age=max_age)

  def subscribe(
    self,
    stream: Stream[T, TargetT],
    /,
    *,
    queue_size: int = DEFAULT_QUEUE_SIZE,
    overflow: OverflowPolicy = DEFAULT_OVERFLOW,
  ) -> AsyncContextManager[AsyncIterator[T]]:
    """Subscribe to a declared Stream of the target; see `Handle.subscribe`.

    Raises:
      UndeclaredUse: if the requirement gives `reads` and `stream` isn't in it.
    """
    self.check_read(stream)
    return self._handle.subscribe(stream, queue_size=queue_size, overflow=overflow)

  def watch(
    self, state: Readable[T, TargetT], /
  ) -> AsyncContextManager[AsyncIterator[T]]:
    """Watch a declared State or Derived value of the target; see `Handle.watch`.

    Raises:
      UndeclaredUse: if the requirement gives `reads` and `state` isn't in it.
    """
    self.check_read(state)
    return self._handle.watch(state)

  def check_read(self, member: object, /):
    """Refuse a member that isn't in `reads`, when the requirement gives `reads`.

    Raises:
      UndeclaredUse: if it isn't.
    """
    reads = self._requirement.reads
    if reads is not None and not any(member is r for r in reads):
      raise self.refuse('reads', member)

  def refuse(self, kind: Literal['calls', 'reads'], member: object, /) -> UndeclaredUse:
    """Log, record and return the violation of using `member` undeclared."""
    requirement = self._requirement
    where = f'{requirement.owner.__name__}.{requirement.name}'
    what = member_name(member)
    declared = requirement.calls if kind == 'calls' else requirement.reads
    names = ', '.join(getattr(d, 'name', repr(d)) for d in declared or ()) or 'none'
    error = UndeclaredUse(
      f'{task_label(self._instance)}: {where} {kind} {what}, which is not declared; '
      f'add {what} to {kind}=[...] of {where} (declared {kind}: {names})'
    )
    log: logging.Logger = getattr(self._instance, 'log', logger)
    log.error('UndeclaredUse: %s', error)
    record = violations(self._instance)
    if record.first is None:
      record.first = error
      record.seen.set()
    return error


def checked_handle(
  requirement: 'BaseRequirement[Any, TargetT]',
  instance: 'Process[Any]',
  handle: 'Handle[TargetT]',
  /,
) -> 'Handle[TargetT]':
  """`handle` wrapped to admit only the requirement's declared uses, cached per raw handle on the instance."""
  cache: dict[int, tuple[object, Any]] = vars(instance).setdefault(
    '_checked_handles', {}
  )
  cached = cache.get(id(handle))
  if cached is None or cached[0] is not handle:
    checked = cast('Handle[TargetT]', CheckedHandle(handle, requirement, instance))
    cached = cache[id(handle)] = (handle, checked)
  return cached[1]


def checked_handles(
  requirement: 'BaseRequirement[Any, TargetT]',
  instance: 'Process[Any]',
  handles: 'Mapping[str, Handle[TargetT]]',
  /,
) -> 'Mapping[str, Handle[TargetT]]':
  """A `require_all`'s handles, each checked, as one read-only mapping cached per attempt."""
  cache: dict[str, tuple[object, Any]] = vars(instance).setdefault(
    '_checked_groups', {}
  )
  cached = cache.get(requirement.name)
  if cached is None or cached[0] is not handles:
    checked = {
      id: checked_handle(requirement, instance, h) for id, h in handles.items()
    }
    cached = cache[requirement.name] = (handles, MappingProxyType(checked))
  return cached[1]


def declared_uses(
  calls: 'Sequence[RPC[Any, ..., Any]] | None',
  reads: 'Sequence[Readable[Any, Any] | Stream[Any, Any]] | None',
  /,
) -> tuple[
  tuple[RPC[Any, ..., Any], ...] | None,
  tuple[Readable[Any, Any] | Stream[Any, Any], ...] | None,
]:
  """`calls` and `reads` as a requirement stores them: each a tuple when given, None (not checked) when not; neither affects the other."""
  return (
    None if calls is None else tuple(calls),
    None if reads is None else tuple(reads),
  )
