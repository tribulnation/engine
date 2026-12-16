"""Per-key task records and per-run attempts."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  Coroutine,
  Mapping,
  NamedTuple,
  Protocol,
)
from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
import asyncio

from tribulnation.engine.process import (
  BaseParams,
  BaseRequirement,
  Process,
  Status,
  StopReason,
  TaskInfo,
)

if TYPE_CHECKING:
  from .cells import Cell
  from .streams import LocalPublisher
  from .handle import Edge, LocalHandle


class Key(NamedTuple):
  """Task key: a process name and a task id."""

  process: str
  id: str


class Target(NamedTuple):
  """A resolved requirement: the declaration, the key it points to, and maybe params.

  A `require_all` declaration resolves to one target per id.
  """

  requirement: BaseRequirement[Any, Any]
  key: Key
  params: BaseParams | None
  """Params to auto-start the target with; `None` for its defaults."""


ACTIVE: frozenset[Status] = frozenset({'starting', 'running', 'waiting', 'stopping'})
"""Statuses of a task that hasn't finished."""


def key_str(key: Key, /) -> str:
  """Display form of a task key, `process/id`."""
  return f'{key.process}/{key.id}'


def now() -> datetime:
  """Current UTC time."""
  return datetime.now(timezone.utc)


class Remote(Protocol):
  """How RPCs reach an attempt that runs on another worker (docs: internals/workers.md#replicas)."""

  def call(
    self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any], /
  ) -> Coroutine[Any, Any, Any]:
    """Run RPC `method` on the attempt and return its result; cancelling the
    call asks that worker to cancel it."""
    ...


@dataclass(eq=False)
class Task:
  """Everything the runtime tracks for one key, across its attempts."""

  process: type[Process[Any]]
  id: str
  params: BaseParams
  targets: dict[str, Target]
  """Resolved requirements, by attribute name, or `RequirementAll.entry` name
  for each id of a `require_all`. Fixed until the next explicit start."""
  explicit: bool
  """Started by a control action; auto-started tasks have `False`."""
  status: Status = 'starting'
  attempt: 'Attempt | None' = None
  """The current or latest attempt."""
  attempts: int = 0
  """Attempts since the last explicit start, including recoveries."""
  policy_attempts: int = 0
  """Attempts counted by `max_attempts`; recoveries don't count."""
  restarts: deque[float] = field(default_factory=deque)
  """Loop times of automatic restarts, for the rolling budget."""
  consecutive: int = 0
  """Policy-driven attempts since an attempt last ran for `reset_after`, for the backoff."""
  stop_requested: StopReason | None = None
  """Set by an explicit stop or engine shutdown; cancels any restart or recovery."""
  stop_signal: asyncio.Event = field(default_factory=asyncio.Event)
  stop_reason: StopReason | None = None
  error: str | None = None
  traceback: str | None = None
  started_at: datetime | None = None
  stopped_at: datetime | None = None
  grace: float = 0.0
  """Longest restart delay among dependents, for the auto-stop grace period."""
  supervisor: 'asyncio.Task[None] | None' = None
  late_cleanup: 'asyncio.Task[None] | None' = None
  """A `shutdown()` that overran its budget; the key can't start until it ends."""
  unneeded: 'asyncio.Task[None] | None' = None
  """Pending auto-stop of an auto-started task nothing requires."""
  stopper: 'asyncio.Task[None] | None' = None
  """An explicit stop in progress, stopping the task's dependents first."""
  cascading: bool = False
  """Being stopped by an explicit stop, of itself or of a task it requires;
  never auto-stopped meanwhile."""
  worker: int | None = None
  """The worker the task runs on, with workers (docs: concepts/workers.md#placement): on the coordinator's
  records and on replicas."""
  replica: bool = False
  """A task another worker runs, followed here for the requirements of this
  worker's tasks: its status, attempts and States are copies, and calls and
  subscriptions go to that worker."""

  @property
  def key(self) -> Key:
    """The task key."""
    return Key(self.process.name, self.id)

  @property
  def active(self) -> bool:
    """Whether the task hasn't finished."""
    return self.status in ACTIVE

  @property
  def blocked(self) -> str | None:
    """Why the finished task's key can't start again yet, if it can't."""
    if self.late_cleanup is not None and not self.late_cleanup.done():
      return 'is still cleaning up'
    if self.attempt is not None and self.attempt.stuck:
      return 'ignored its stop and is still running'

  def info(self) -> TaskInfo:
    """Lifecycle snapshot for the control plane."""
    return TaskInfo[BaseParams](
      process=self.process.name,
      id=self.id,
      params=self.params,
      status=self.status,
      attempt=self.attempts,
      stop_reason=self.stop_reason,
      error=self.error,
      traceback=self.traceback,
      started_at=self.started_at,
      stopped_at=self.stopped_at,
    )


@dataclass(eq=False)
class Attempt:
  """One run of a task: a fresh instance, States, Streams and handles."""

  task: Task
  number: int
  cells: 'dict[str, Cell[Any]]' = field(default_factory=dict)
  """The owner's States, reset to their defaults, and Derived values, by
  attribute name."""
  publishers: 'dict[str, LocalPublisher[Any]]' = field(default_factory=dict)
  """The owner's Streams, by attribute name."""
  edges: 'dict[str, Edge]' = field(default_factory=dict)
  """Bound requirements, by the names in `Task.targets`, once they hold."""
  groups: 'dict[str, Mapping[str, LocalHandle[Any]]]' = field(default_factory=dict)
  """Handles of each `require_all` declaration by target id, by attribute
  name, once requirements hold."""
  instance: Process[Any] = field(init=False, repr=False)
  run: 'asyncio.Task[Any] | None' = None
  reason: StopReason | None = None
  """Why the run was cancelled, once something cancels it."""
  cancels: int = 0
  """Times the run was cancelled; more than one means it ignored a cancellation."""
  canceller: 'asyncio.Task[None] | None' = None
  """Cancels the run again until it ends, once something cancels it."""
  abandoned: 'asyncio.Future[None] | None' = None
  """Resolved when the run ignored cancellation past `stop_timeout`; the
  supervisor then moves on without it."""
  cleaning: bool = False
  """Inside `shutdown()`."""
  launched: set[Key] = field(default_factory=set)
  """Requirements this attempt auto-started; it starts each at most once."""
  running_since: float | None = None
  """Loop time the run started, once it has."""
  remote: Remote | None = None
  """Where RPCs go, on a replica's attempt: the worker that runs it."""

  @property
  def label(self) -> str:
    """Display form, `process/id#number`."""
    return f'{key_str(self.task.key)}#{self.number}'

  @property
  def stuck(self) -> bool:
    """Whether the run was abandoned and is still running."""
    return (
      self.abandoned is not None
      and self.abandoned.done()
      and self.run is not None
      and not self.run.done()
    )


current: ContextVar[Attempt | None] = ContextVar('engine_attempt', default=None)
"""The attempt whose code is running: its run, cleanup, supervisor, or an RPC into it."""


def enter_attempt(attempt: Attempt | None, /):
  """Make `attempt` current and, with metrics on, give its code the root SDK Context, whose middleware feeds `venue.*`.

  For code that starts in a fresh or foreign contextvars Context: a new attempt,
  an RPC served for another worker, the sim harness.
  """
  from tribulnation.engine.metrics.registry import registry

  current.set(attempt)
  if (
    registry.enabled
  ):  # off: no Context, so SDK calls skip the middleware machinery entirely
    from tribulnation.engine.metrics.sdk import ROOT
    from tribulnation.sdk import Context

    Context.set_current(ROOT)
