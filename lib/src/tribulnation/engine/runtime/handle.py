"""Bound requirements and the handles that use them (docs: concepts/requirements.md#what-holds-means)."""

from typing_extensions import (
  Any,
  AsyncGenerator,
  AsyncIterator,
  Callable,
  Coroutine,
  ParamSpec,
  TypeVar,
  cast,
)
from contextlib import asynccontextmanager
from contextvars import copy_context
from dataclasses import dataclass, field
import asyncio

from tribulnation.engine.process import (
  RPC,
  Handle,
  OverflowPolicy,
  Process,
  Readable,
  Stale,
  Status,
  Stream,
  Unavailable,
)
from tribulnation.engine.process.stream import DEFAULT_OVERFLOW, DEFAULT_QUEUE_SIZE

from .cells import LocalWatch
from .streams import LocalInbox, LocalPublisher
from .task import Attempt, Key, current, key_str

P = ParamSpec('P')
T = TypeVar('T')
TargetT = TypeVar('TargetT', bound=Process[Any])


@dataclass(eq=False)
class Edge:
  """A dependent attempt bound to its target, for one requirement.

  A hard edge is bound to one target attempt and never switches; `holds` turns
  false for good on dependency loss, which cancels pending calls and fails
  subscriptions and watches. An optional edge (docs: concepts/requirements.md#optional-requirements) follows the target's task
  key: it loses and regains `holds` as the target becomes unavailable and
  available, rebinding to each new attempt; its watches follow it (docs: concepts/requirements.md#optional-requirements).
  """

  dependent: Attempt
  name: str
  """The requirement's attribute name, or its `RequirementAll.entry` name."""
  ready: Callable[[Handle[Any]], bool]
  """The requirement's `Requirement.ready`."""
  key: Key
  """The target's task key."""
  target: Attempt | None
  """The bound target attempt; `None` on an optional edge never yet available."""
  optional: bool = False
  holds: bool = True
  calls: 'set[asyncio.Task[Any]]' = field(default_factory=set)
  """RPCs in flight through this edge."""
  subscriptions: list[tuple[LocalPublisher[Any], LocalInbox[Any]]] = field(
    default_factory=list
  )
  watches: list[LocalWatch[Any]] = field(default_factory=list)
  """State and Derived watches through this edge."""
  holding: asyncio.Event = field(default_factory=asyncio.Event)
  """Set while the edge holds, for watches waiting on an optional target."""
  handle: 'LocalHandle[Any]' = field(init=False)
  """The dependent's handle, failing with `Unavailable` once the edge is lost."""
  probe: 'LocalHandle[Any]' = field(init=False)
  """Unchecked handle for evaluating `when`."""

  def __post_init__(self):
    self.handle = LocalHandle(self, checked=True)
    self.probe = LocalHandle(self, checked=False)
    if self.holds:
      self.holding.set()

  def restore(self, target: Attempt, /):
    """Hold again, bound to `target`: an optional edge whose target became available."""
    self.target = target
    self.holds = True
    self.holding.set()

  @property
  def attempt(self) -> Attempt:
    """The bound target attempt.

    Raises:
      Unavailable: on an optional edge that has never been available.
    """
    if self.target is None:
      raise Unavailable(f'{key_str(self.key)} is not available')
    return self.target

  def lose(self):
    """Stop holding: cancel pending calls, and fail subscriptions and watches."""
    self.holds = False
    self.holding.clear()
    verb = 'is not available' if self.optional else 'no longer holds'
    error = Unavailable(f'{key_str(self.key)} {verb}')
    for call in list(self.calls):
      call.cancel()
    for publisher, inbox in self.subscriptions:
      publisher.unsubscribe(inbox)
      inbox.fail(error)
    self.subscriptions.clear()
    for watch in self.watches:
      watch.stop(error)
    self.watches.clear()


@dataclass(eq=False)
class LocalHandle(Handle[TargetT]):
  """`Handle` for a target attempt in the same event loop."""

  edge: Edge
  checked: bool
  """Fail with `Unavailable` when the edge no longer holds."""

  @property
  def id(self) -> str:
    """Target task id."""
    return self.edge.key.id

  @property
  def status(self) -> Status:
    """Target task's lifecycle status, `'stopped'` if it never started."""
    target = self.edge.target
    return 'stopped' if target is None else target.task.status

  @property
  def available(self) -> bool:
    """Whether the target can be used now; always true on a hard handle while it holds."""
    return self.edge.holds

  @property
  def optional(self) -> bool:
    """Whether the requirement is optional: the handle follows the target across losses."""
    return self.edge.optional

  def check(self):
    """Raise `Unavailable` if this handle may not be used now."""
    if self.checked and not self.edge.holds:
      verb = 'is not available' if self.edge.optional else 'no longer holds'
      raise Unavailable(
        f'{key_str(self.edge.key)} {verb} for {self.edge.dependent.label}'
      )

  async def call(
    self, method: RPC[TargetT, P, T], /, *args: P.args, **kwargs: P.kwargs
  ) -> T:
    """Call an RPC on the target, within `method.timeout`.

    The call runs as its own asyncio task, attributed to the target attempt,
    so dependency loss can cancel it without cancelling the caller. A
    replica's call goes to the worker that runs the target (docs: internals/workers.md#replicas).
    """
    self.check()
    target = self.edge.attempt
    context = copy_context()
    context.run(current.set, target)
    if (remote := target.remote) is not None:
      job: Coroutine[Any, Any, T] = remote.call(method.name, args, kwargs)
    else:
      job = method.invoke(cast(TargetT, target.instance), *args, **kwargs)
    call = asyncio.create_task(
      job, name=f'{target.label}.{method.name}', context=context
    )
    self.edge.calls.add(call)
    call.add_done_callback(self.edge.calls.discard)
    try:
      async with asyncio.timeout(method.timeout):
        return await call
    except asyncio.CancelledError:
      caller = asyncio.current_task()
      if call.cancelled() and not self.edge.holds:
        if caller is None or caller.cancelling() == 0:
          self.check()
      raise

  def get(self, state: Readable[T, TargetT], /, *, max_age: float | None = None) -> T:
    """Read a State or Derived value of the target."""
    self.check()
    target = self.edge.attempt
    cell = target.cells[state.name]
    if max_age is not None and (age := cell.age()) > max_age:
      raise Stale(
        f'{key_str(target.task.key)}.{state.name} is {age:.3f}s old, '
        f'more than {max_age}s'
      )
    return cell()

  @asynccontextmanager
  async def subscribe(
    self,
    stream: Stream[T, TargetT],
    /,
    *,
    queue_size: int = DEFAULT_QUEUE_SIZE,
    overflow: OverflowPolicy = DEFAULT_OVERFLOW,
  ) -> AsyncIterator[AsyncIterator[T]]:
    """Subscribe to a Stream of the target, with a bounded inbox."""
    self.check()
    publisher = self.edge.attempt.publishers[stream.name]
    inbox = publisher.subscribe(queue_size=queue_size, overflow=overflow)
    subscription = (publisher, inbox)
    self.edge.subscriptions.append(subscription)
    try:
      yield inbox
    finally:
      publisher.unsubscribe(inbox)
      inbox.close()
      self.edge.subscriptions = [
        s for s in self.edge.subscriptions if s[1] is not inbox
      ]

  @asynccontextmanager
  async def watch(
    self, state: Readable[T, TargetT], /
  ) -> AsyncIterator[AsyncIterator[T]]:
    """Watch a State or Derived value of the target: its current value, then each update.

    On an optional handle the watch follows the target: it waits while the
    target is unavailable, then delivers the current value of each new attempt
    and its updates (docs: concepts/requirements.md#optional-requirements).
    """
    if self.edge.optional and self.checked:
      values = self.follow(state)
      try:
        yield values
      finally:
        await values.aclose()
    else:
      self.check()
      watch = self.open(state)
      try:
        yield watch.inbox
      finally:
        self.close(watch)

  async def follow(self, state: Readable[T, TargetT], /) -> AsyncGenerator[T, None]:
    """Values of `state` across the optional target's losses and returns.

    Each watch opens on the attempt the edge holds when this resumes: `holding`
    wakes its waiters even if the edge is lost again before they run, as when
    a replica takes a new task on its key and is then dropped by the directory,
    which still says the old one stopped (docs: internals/workers.md#replicas).
    A watch opened then would be bound to an attempt the edge no longer holds:
    it would yield that attempt's values instead of waiting, and the edge's
    return wouldn't move it to the new attempt.
    """
    while True:
      while not self.edge.holds:
        await self.edge.holding.wait()
      watch = self.open(state)
      try:
        async for value in watch.inbox:
          yield value
      except Unavailable:
        pass
      finally:
        self.close(watch)

  def open(self, state: Readable[T, TargetT], /) -> LocalWatch[T]:
    """Start watching `state` on the attempt the edge holds, failing with its next loss."""
    watch = LocalWatch(self.edge.attempt.cells[state.name])
    self.edge.watches.append(watch)
    return watch

  def close(self, watch: LocalWatch[Any], /):
    """Stop `watch` and forget it."""
    watch.stop()
    self.edge.watches = [w for w in self.edge.watches if w is not watch]
