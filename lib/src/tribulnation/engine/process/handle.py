"""Typed handles to required tasks, and requirement declarations (docs: concepts/requirements.md#using-a-handle)."""

from typing_extensions import (
  TYPE_CHECKING,
  AbstractSet,
  Any,
  AsyncContextManager,
  AsyncIterator,
  Callable,
  Generic,
  Mapping,
  ParamSpec,
  Protocol,
  Self,
  Sequence,
  TypeAlias,
  TypeVar,
  overload,
)
from dataclasses import InitVar, dataclass, field

from .lifecycle import Status
from .rpc import RPC
from .state import Derived, Readable, State
from .stream import DEFAULT_OVERFLOW, DEFAULT_QUEUE_SIZE, OverflowPolicy, Stream
from .uses import checked_handle, checked_handles, declared_uses

if TYPE_CHECKING:
  from .process import BaseParams, Process

P = ParamSpec('P')
T = TypeVar('T')
TargetT = TypeVar('TargetT', bound='Process[Any]')
RequiredT = TypeVar('RequiredT', bound='Process[Any]')
SelfT = TypeVar('SelfT', bound='Process[Any]')

KeyResult: TypeAlias = 'str | tuple[str, BaseParams]'
"""What a key function returns: the target's id, or its id and auto-start params."""
KeysResult: TypeAlias = 'AbstractSet[str] | Mapping[str, BaseParams]'
"""What a `require_all` key function returns: target ids, or ids mapped to auto-start params."""
Calls: TypeAlias = 'Sequence[RPC[RequiredT, ..., Any]] | None'
Reads: TypeAlias = 'Sequence[Readable[Any, RequiredT] | Stream[Any, RequiredT]] | None'


class Unavailable(Exception):
  """A handle's target can't be used right now.

  A hard handle raises it during cleanup after its target stopped holding
  (docs: concepts/requirements.md#when-a-requirement-is-lost); outside cleanup, dependency loss cancels the dependent
  instead. An optional handle raises it whenever its target isn't available
  (docs: concepts/requirements.md#optional-requirements).
  """


class Handle(Protocol[TargetT]):
  """Use of one required task: its RPCs, Streams, States and status (docs: concepts/requirements.md#using-a-handle).

  Only members declared on `TargetT` type-check. A handle belongs to the
  dependent's attempt and never switches to a new target attempt.
  """

  @property
  def id(self) -> str:
    """Target task id."""
    ...

  @property
  def status(self) -> Status:
    """Target task's lifecycle status."""
    ...

  @property
  def available(self) -> bool:
    """Whether the target can be used now: running, with `when` true (docs: concepts/requirements.md#optional-requirements).

    Always true on a hard handle while the dependent runs.
    """
    ...

  @property
  def optional(self) -> bool:
    """Whether the requirement is optional (docs: concepts/requirements.md#optional-requirements): its loss is temporary."""
    ...

  async def call(
    self, method: RPC[TargetT, P, T], /, *args: P.args, **kwargs: P.kwargs
  ) -> T:
    """Call an RPC on the target, within `method.timeout`.

    Raises:
      TimeoutError: if the call outlives its deadline.
      Unavailable: during cleanup, if the target no longer holds.
    """
    ...

  def get(
    self,
    state: Readable[T, TargetT],
    /,
    *,
    max_age: float | None = None,
  ) -> T:
    """Read a State or Derived value of the target.

    Args:
      state: The State or Derived value, as declared on the target class.
      max_age: Maximum age in seconds of the value; a Derived value is as old
        as its oldest dependency.

    Raises:
      Stale: if the value is older than `max_age`.
      Unavailable: during cleanup, if the target no longer holds.
    """
    ...

  def subscribe(
    self,
    stream: Stream[T, TargetT],
    /,
    *,
    queue_size: int = DEFAULT_QUEUE_SIZE,
    overflow: OverflowPolicy = DEFAULT_OVERFLOW,
  ) -> AsyncContextManager[AsyncIterator[T]]:
    """Subscribe to a Stream of the target, with a bounded inbox.

    Args:
      stream: The Stream, as declared on the target class.
      queue_size: Inbox capacity.
      overflow: What happens when the inbox is full.

    Raises:
      Unavailable: during cleanup, if the target no longer holds. An active
        subscription then fails with it too.
      Overflow: from the subscription, with `overflow='fail'`, if it falls
        behind by more than `queue_size` events.
    """
    ...

  def watch(
    self, state: Readable[T, TargetT], /
  ) -> AsyncContextManager[AsyncIterator[T]]:
    """Watch a State or Derived value of the target (docs: concepts/requirements.md#using-a-handle).

    The iterator yields the current value immediately, then the value after
    each owner update; a `set` that leaves the value unchanged is not an
    update (docs: concepts/processes.md#members), but a Derived value's recomputation always is,
    even to an equal result. It keeps only the newest undelivered value, so a
    slow consumer skips to the latest one rather than queueing stale ones. On a
    hard handle it belongs to the dependent's attempt and the target attempt.
    On an optional handle it follows the target (docs: concepts/requirements.md#optional-requirements): while the
    target is unavailable it waits, and once a new attempt is available it
    yields that attempt's current value, then its updates.

    Args:
      state: The State or Derived value, as declared on the target class.

    Raises:
      Unavailable: on a hard handle during cleanup, if the target no longer
        holds. An active watch then fails with it too, after any value it
        hadn't delivered yet. An optional handle's watch never raises it.

    Examples:
      ```python
      async with self.book.watch(BookListener.book) as books:
        async for book in books:
          self.requote(book)
      ```
    """
    ...

  @staticmethod
  def require(
    process: type[RequiredT],
    /,
    *,
    calls: 'Calls[RequiredT]' = None,
    reads: 'Reads[RequiredT]' = None,
    when: 'Readable[bool, RequiredT] | Callable[[Handle[RequiredT]], bool] | None' = None,
    optional: bool = False,
    colocate: bool = False,
  ) -> 'Callable[[Callable[[SelfT], KeyResult]], Requirement[SelfT, RequiredT]]':
    """Declare a requirement, keyed by a function of the dependent's params.

    The key function takes only `self`, returns the target's id, or its id and
    the params to auto-start it with, and must only read `self.params` and
    `self.id`: it runs on an uninitialized instance before any attempt exists.
    The returned params must be an instance of the target's params model; the
    type checker can't tie them to `process`, so the runtime checks. Require several tasks of a process with
    separate declarations.

    Args:
      process: The required process.
      calls: The RPCs of `process` the dependent calls (docs: concepts/requirements.md#declared-uses); its
        handle refuses any other call with `UndeclaredUse`. `[]` allows no
        call; None (the default) doesn't check calls (`tn engine check` warns,
        W011). Independent of `reads`.
      reads: Every State, Derived value and Stream of `process` it uses: `get`,
        `watch`, `subscribe`, `wake_on`, `@Process.on`; its handle refuses any
        other read. `[]` allows no read; None (the default) doesn't check
        reads (W011). Independent of `calls`.
      when: A boolean State or Derived value of `process`, or a synchronous,
        side-effect-free predicate over its handle, that must hold while the
        dependent runs.
        Predicates must not raise; one that does counts as not holding.
      optional: Declare an optional requirement (docs: concepts/requirements.md#optional-requirements): planned and
        auto-started like any other, but not a precondition, and its loss
        doesn't stop the dependent. Its handle raises `Unavailable` while the
        target isn't available, and follows the target across restarts.
      colocate: Run the target on the same worker as the dependent (docs: concepts/workers.md#placement),
        so their IPC never leaves the process: for partners whose calls and
        State reads are on the dependent's hot path, like a Maker and its
        Hedger. Colocation is transitive, and a target several dependents
        colocate with puts them all on its worker. Without workers it has no
        effect.

    Examples:
      ```python
      @Handle.require(Hedger, when=Hedger.connected)
      def hedger(self) -> str:
        return self.params.maker


      # Or with the params to auto-start it with:
      @Handle.require(Hedger, when=Hedger.connected)
      def hedger(self) -> tuple[str, HedgerParams]:
        return self.params.maker, HedgerParams(listen=self.params.maker)
      ```
    """

    predicate = state_predicate(when) if isinstance(when, (State, Derived)) else when
    state = when if isinstance(when, (State, Derived)) else None
    declared = declared_uses(calls, reads)

    def decorator(
      key: Callable[[SelfT], KeyResult],
    ) -> 'Requirement[SelfT, RequiredT]':
      return Requirement(process, key, predicate, optional, colocate, *declared, state)

    return decorator

  @staticmethod
  def require_all(
    process: type[RequiredT],
    /,
    *,
    calls: 'Calls[RequiredT]' = None,
    reads: 'Reads[RequiredT]' = None,
    when: 'Readable[bool, RequiredT] | Callable[[Handle[RequiredT]], bool] | None' = None,
    optional: bool = False,
    colocate: bool = False,
  ) -> 'Callable[[Callable[[SelfT], KeysResult]], RequirementAll[SelfT, RequiredT]]':
    """Declare one requirement per target id, keyed by a function of the dependent's params.

    The key function returns a set of target ids, auto-started with their
    defaults like a plain id from `require`, or a mapping from each id to the
    params to auto-start it with. Like `require`'s, it takes only `self` and
    must only read `self.params` and `self.id`. Each id is a requirement of its
    own, with the same `when` and `optional`: planned, auto-started, a
    precondition unless optional, and lost on its own (docs: concepts/requirements.md#requirements-on-a-set-of-tasks). An
    empty result requires nothing.

    The attribute is a read-only mapping from each target id to its handle,
    in no particular order.

    Args:
      process: The required process.
      calls: As for `require`, for every entry.
      reads: As for `require`, for every entry.
      when: As for `require`, evaluated against each target separately.
      optional: Declare every entry an optional requirement (docs: concepts/requirements.md#optional-requirements).
      colocate: Run every target on the dependent's worker, as for `require`.

    Examples:
      ```python
      @Handle.require_all(BookListener, when=BookListener.live, optional=True)
      def hedge_books(self) -> dict[str, BookParams]:
        return {m: BookParams(market=m) for m in self.params.hedges}


      async def run(self):
        for market, book in self.hedge_books.items():
          ...
      ```
    """

    predicate = state_predicate(when) if isinstance(when, (State, Derived)) else when
    state = when if isinstance(when, (State, Derived)) else None
    declared = declared_uses(calls, reads)

    def decorator(
      key: Callable[[SelfT], KeysResult],
    ) -> 'RequirementAll[SelfT, RequiredT]':
      return RequirementAll(
        process, key, predicate, optional, colocate, *declared, state
      )

    return decorator


@dataclass(eq=False)
class BaseRequirement(Generic[SelfT, TargetT]):
  """What `Requirement` and `RequirementAll` share: target, key function, `when`, `optional`, `colocate`."""

  target: type[TargetT]
  key: Callable[[SelfT], Any]
  """Maps the dependent's `self.params` to its targets' ids, and maybe their params."""
  when: Callable[[Handle[TargetT]], bool] | None = None
  """Must hold while the dependent runs; a `when=State` shorthand is stored as a predicate."""
  optional: bool = False
  """Not a precondition, and its loss doesn't stop the dependent (docs: concepts/requirements.md#optional-requirements)."""
  colocate: bool = False
  """The target runs on the dependent's worker (docs: concepts/workers.md#placement)."""
  calls: 'tuple[RPC[TargetT, ..., Any], ...] | None' = None
  """Declared RPCs of the target; None: calls aren't checked (docs: concepts/requirements.md#declared-uses)."""
  reads: 'tuple[Readable[Any, TargetT] | Stream[Any, TargetT], ...] | None' = None
  """Declared States, Derived values and Streams of the target; None: reads aren't checked."""
  state: InitVar['Readable[bool, TargetT] | None'] = None
  owner: 'type[Process[Any]]' = field(init=False, repr=False)
  name: str = field(init=False, repr=False)

  def __post_init__(self, state: 'Readable[bool, TargetT] | None'):
    # Not a field: one typed by a descriptor would read as its `__get__` type.
    self.when_state: Readable[bool, TargetT] | None = state
    """The State or Derived value of a `when=State` shorthand; None for a predicate or no `when`."""

  def __set_name__(self, owner: 'type[Process[Any]]', name: str):
    self.owner = owner
    self.name = name

  @property
  def checked(self) -> bool:
    """Whether its handle is a checked one: `calls` or `reads` is given (each side is checked on its own)."""
    return self.calls is not None or self.reads is not None

  def resolve(self, instance: SelfT, /) -> object:
    """The key function's result for the probe instance's params, unchecked."""
    return self.key(instance)

  def ready(self, handle: Handle[TargetT], /) -> bool:
    """Evaluate `when` against the target, with no implicit truthiness.

    Predicates must not raise; the runtime treats an exception as not ready.

    Raises:
      TypeError: if a predicate returns something other than a bool.
    """
    if self.when is None:
      return True
    result = self.when(handle)
    if not isinstance(result, bool):
      raise TypeError(
        f'when predicate of {self.name!r} returned {type(result).__name__}, not bool'
      )
    return result


@dataclass(eq=False)
class Requirement(BaseRequirement[SelfT, TargetT]):
  """A dependency declared on a process class with `Handle.require`."""

  @overload
  def __get__(self, instance: None, owner: type[Any]) -> Self: ...
  @overload
  def __get__(self, instance: SelfT, owner: type[Any]) -> Handle[TargetT]: ...
  def __get__(self, instance: SelfT | None, owner: type[Any]) -> Any:
    if instance is None:
      return self
    handle = instance.binding.handle(self)
    return checked_handle(self, instance, handle) if self.checked else handle


@dataclass(eq=False)
class RequirementAll(BaseRequirement[SelfT, TargetT]):
  """Dependencies on a set of tasks of one process, declared with `Handle.require_all`.

  The runtime expands it into one requirement per target id, named by `entry`.
  """

  def entry(self, id: str, /) -> str:
    """The name of the requirement on target `id`, e.g. `hedge_books[hl::BTC]`."""
    return f'{self.name}[{id}]'

  @overload
  def __get__(self, instance: None, owner: type[Any]) -> Self: ...
  @overload
  def __get__(
    self, instance: SelfT, owner: type[Any]
  ) -> Mapping[str, Handle[TargetT]]: ...
  def __get__(self, instance: SelfT | None, owner: type[Any]) -> Any:
    if instance is None:
      return self
    handles = instance.binding.handles(self)
    return checked_handles(self, instance, handles) if self.checked else handles


def state_predicate(
  state: Readable[bool, TargetT], /
) -> Callable[[Handle[TargetT]], bool]:
  """The predicate for a `when=State[bool]` or `when=Derived[bool]` shorthand."""

  def predicate(handle: Handle[TargetT]) -> bool:
    return handle.get(state)

  return predicate
