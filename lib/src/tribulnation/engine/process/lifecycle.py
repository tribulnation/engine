"""Task lifecycle values and the control plane interface (docs: concepts/supervision.md#statuses)."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  Callable,
  Generic,
  Literal,
  Protocol,
  TypeVar,
)
from dataclasses import dataclass
from datetime import datetime
import math
import random

if TYPE_CHECKING:
  from .process import BaseParams, Process

ParamsT = TypeVar('ParamsT', bound='BaseParams')
InfoParamsT = TypeVar(
  'InfoParamsT', bound='BaseParams', covariant=True, default='BaseParams'
)

Status = Literal['starting', 'running', 'waiting', 'stopping', 'stopped', 'error']
"""
- `starting`: an attempt is scheduled but not started, including a restart delay
- `waiting`: the attempt waits for its requirements to hold, at first start or
  after dependency loss
- `running`: inside `run()`
- `stopping`: `shutdown(reason)` is running
- `stopped`: ended by an explicit stop or engine shutdown
- `error`: ended by an error, with no restart left
"""

StopReason = Literal['requested', 'error', 'dependency', 'shutdown']
"""
- `requested`: an explicit stop, or `run()` returning normally
- `error`: an exception in `run()`
- `dependency`: a requirement stopped holding
- `shutdown`: the engine is stopping
"""


class ControlError(Exception):
  """A control action was refused before changing anything."""


class AlreadyRunning(ControlError):
  """The key already has an active task, or its cleanup is still running (docs: internals/task-lifecycle.md#from-a-request-to-a-plan)."""


class UnmetDependency(ControlError):
  """Required tasks are missing and can't be auto-started (docs: concepts/requirements.md#auto-start-and-auto-stop)."""

  def __init__(self, key: str, missing: list[str]):
    self.key = key
    """The task whose requirements are missing, as `process/id`."""
    self.missing = missing
    """Every missing task key, as `process/id`."""
    super().__init__(f'{key}: unmet dependency on {", ".join(missing)}')

  def __reduce__(self):
    return type(self), (self.key, self.missing)


class ParamsConflict(ControlError):
  """A requirement asks for a task with other params than it has (docs: concepts/requirements.md#auto-start-and-auto-stop).

  Either the task is active with other params, or another requirement in the
  same plan asks for it with other params. Requirements returning a plain id
  never conflict.
  """

  def __init__(self, key: str, *, running: 'BaseParams', requested: 'BaseParams'):
    self.key = key
    """The conflicting task key, as `process/id`."""
    self.running = running
    """The params it runs with, or the ones another requirement asked for first."""
    self.requested = requested
    """The params the requirement asks for."""
    super().__init__(
      f'{key}: params conflict: has {running!r}, requested {requested!r}'
    )

  def __reduce__(self):
    return _params_conflict, (self.key, self.running, self.requested)


def _params_conflict(
  key: str, running: 'BaseParams', requested: 'BaseParams'
) -> ParamsConflict:
  """Rebuild a `ParamsConflict` sent to another process: its params are keyword-only."""
  return ParamsConflict(key, running=running, requested=requested)


class TaskIdMismatch(ControlError):
  """A task is started under another id than its process's `task_id()` gives for its params (docs: concepts/processes.md#details).

  Dependents key their requirements by that id, so a task under another id
  would be a second, unused task.
  """

  def __init__(self, key: str, *, process: str, expected: str):
    self.key = key
    """The refused task, as `process/id`."""
    self.process = process
    """The process class name."""
    self.expected = expected
    """The id `task_id()` gives for these params."""
    super().__init__(
      f'{key}: {process}.task_id() is {expected!r} for these params; '
      'start it under that id'
    )

  def __reduce__(self):
    return _task_id_mismatch, (self.key, self.process, self.expected)


def _task_id_mismatch(key: str, process: str, expected: str) -> TaskIdMismatch:
  """Rebuild a `TaskIdMismatch` sent to another process: its fields are keyword-only."""
  return TaskIdMismatch(key, process=process, expected=expected)


class DependencyCycle(ControlError):
  """Requirements between processes loop back (docs: internals/task-lifecycle.md#from-a-request-to-a-plan).

  A `require` declaration resolves to exactly one id, so a cycle between
  processes can always become a cycle between task keys; it's rejected at
  registration, including through `require_all`.
  """

  def __init__(self, cycle: list[str]):
    self.cycle = cycle
    """The process names along the cycle, first and last equal."""
    super().__init__(f'dependency cycle: {" -> ".join(cycle)}')

  def __reduce__(self):
    return type(self), (self.cycle,)


class PlacementConflict(ControlError):
  """Tasks that must share a worker already run on different ones (docs: concepts/workers.md#placement).

  Colocated requirements put a dependent and its target on one worker, and a
  running task never moves, so a start that would join tasks already running
  on different workers is refused before anything starts.
  """

  def __init__(self, key: str, workers: dict[str, int]):
    self.key = key
    """The task being started, as `process/id`."""
    self.workers = workers
    """The running tasks it must share a worker with, as `process/id`, and their workers."""
    running = ', '.join(
      f'{task} on worker {worker}' for task, worker in workers.items()
    )
    super().__init__(f'{key}: must share a worker with {running}')

  def __reduce__(self):
    return type(self), (self.key, self.workers)


@dataclass(frozen=True, kw_only=True)
class RestartLimit:
  """At most `max_restarts` automatic restarts in any rolling `within` seconds."""

  max_restarts: int
  within: float
  """Rolling window in seconds."""

  def __post_init__(self):
    if self.max_restarts < 0:
      raise ValueError('max_restarts must be non-negative')
    if not (math.isfinite(self.within) and self.within > 0):
      raise ValueError('within must be finite and positive')


@dataclass(frozen=True, kw_only=True)
class RestartPolicy:
  """When and how to restart a task after an attempt ends (docs: concepts/supervision.md#restart-policy).

  An explicit start or restart resets both budgets and the backoff. Recovery from
  `waiting` consumes neither.

  Before the n-th consecutive policy-driven attempt the supervisor waits
  `min(delay * backoff ** (n - 1), max_delay)`; the count resets once an attempt has
  run for `reset_after` seconds.

  Examples:
    ```python
    restart = RestartPolicy(
      on='error', delay=5, limit=RestartLimit(max_restarts=5, within=60)
    )
    # Crash loops back off 5, 10, 20, ... up to 120 s.
    restart = RestartPolicy(on='error', delay=5, backoff=2, max_delay=120)
    ```
  """

  on: Literal['never', 'error', 'always'] = 'never'
  delay: float = 0.0
  """Seconds between policy-driven attempts."""
  max_attempts: int | None = None
  """Total attempts per explicit start, including the first."""
  limit: RestartLimit | None = None
  """Rolling budget of automatic restarts."""
  backoff: float = 1.0
  """Factor applied to `delay` per consecutive policy-driven attempt; 1 keeps it constant."""
  max_delay: float | None = None
  """Cap on the backed-off delay; `None` for no cap."""
  reset_after: float = 60.0
  """Seconds an attempt must run before ending for the backoff to reset."""
  jitter: float = 0.0
  """Fraction the delay is spread by at random, each way: `0.5` waits 50-150% of it, so
  tasks that fail together (one dropped venue socket) don't all restart together.
  `0` keeps the delay exact."""

  def __post_init__(self):
    if not (math.isfinite(self.delay) and self.delay >= 0):
      raise ValueError('delay must be finite and non-negative')
    if self.max_attempts is not None and self.max_attempts < 1:
      raise ValueError('max_attempts must be at least 1')
    if not (math.isfinite(self.backoff) and self.backoff >= 1):
      raise ValueError('backoff must be finite and at least 1')
    if self.max_delay is not None and not (
      math.isfinite(self.max_delay) and self.max_delay >= self.delay
    ):
      raise ValueError('max_delay must be finite and at least delay')
    if not (math.isfinite(self.reset_after) and self.reset_after >= 0):
      raise ValueError('reset_after must be finite and non-negative')
    if not (math.isfinite(self.jitter) and 0 <= self.jitter < 1):
      raise ValueError('jitter must be at least 0 and below 1')

  def delay_before(
    self,
    consecutive: int,
    /,
    *,
    uniform: Callable[[float, float], float] = random.uniform,
  ) -> float:
    """Seconds to wait before the `consecutive`-th consecutive policy-driven attempt (from 1).

    The backed-off delay, capped at `max_delay`, then spread by `jitter`.
    """
    try:
      delay = self.delay * self.backoff ** max(consecutive - 1, 0)
    except OverflowError:  # about 1,000 doublings: past any cap
      delay = math.inf if self.delay else 0.0
    if self.max_delay is not None:
      delay = min(delay, self.max_delay)
    if self.jitter:
      delay *= uniform(1 - self.jitter, 1 + self.jitter)
    return delay

  @property
  def longest_delay(self) -> float:
    """The longest delay the policy can wait: `max_delay`, else `delay`, plus `jitter`.

    With an uncapped backoff the wait can exceed this; a dependent that outwaits
    a target's auto-stop grace re-plans and auto-starts it on its next attempt.
    """
    longest = self.max_delay if self.max_delay is not None else self.delay
    return longest * (1 + self.jitter)


@dataclass(frozen=True, kw_only=True)
class TaskInfo(Generic[InfoParamsT]):
  """Lifecycle snapshot of one task, as returned by the control plane."""

  process: str
  """Process name."""
  id: str
  params: InfoParamsT
  status: Status
  attempt: int
  """Attempt number since the last explicit start, from 1."""
  stop_reason: StopReason | None
  """Why the latest attempt ended, if it has."""
  error: str | None
  """The latest attempt's error, as `Type: message`."""
  traceback: str | None
  """The latest attempt's error traceback."""
  started_at: datetime | None
  stopped_at: datetime | None


class Tasks(Protocol):
  """The control plane (docs: concepts/processes.md#control-plane), as seen from a process.

  Actions are attributed to the calling task. `get` and `list` inspect
  lifecycle only; they grant no IPC access.
  """

  async def start(
    self, process: 'type[Process[ParamsT]]', id: str, params: ParamsT, /
  ) -> TaskInfo[ParamsT]:
    """Start a task, auto-starting the dependencies it can.

    Raises:
      AlreadyRunning: if the key is active.
      UnmetDependency: if a required task is missing and can't be auto-started.
      ParamsConflict: if a requirement asks for other params than a task has.
      DependencyCycle: if the process's requirements form a cycle.
    """
    ...

  async def stop(self, process: 'type[Process[Any]]', id: str, /):
    """Stop every task that requires a task, dependents first, then the task.

    Each runs its `shutdown('requested')`.
    """
    ...

  async def restart(
    self,
    process: 'type[Process[ParamsT]]',
    id: str,
    params: ParamsT | None = None,
    /,
  ) -> TaskInfo[ParamsT]:
    """Stop and start a task, with new params or its current ones."""
    ...

  def get(
    self, process: 'type[Process[ParamsT]]', id: str, /
  ) -> TaskInfo[ParamsT] | None:
    """Lifecycle snapshot of a task, if it exists."""
    ...

  def list(self) -> list[TaskInfo]:
    """Lifecycle snapshots of every task."""
    ...
