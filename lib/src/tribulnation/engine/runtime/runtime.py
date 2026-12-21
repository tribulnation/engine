"""The local runtime: registry, control plane and lifecycle wiring (docs: internals/task-lifecycle.md#task-records-and-attempts)."""

from typing_extensions import TYPE_CHECKING, Any, Mapping, Sequence, TypeVar, cast
from contextvars import Context
from types import TracebackType
from dataclasses import dataclass, field
from functools import partial
import asyncio
import inspect
import logging

from tribulnation.engine.metrics.registry import Clock, registry as metrics_registry
from tribulnation.engine.process import (
  AlreadyRunning,
  BaseParams,
  ControlError,
  DependencyCycle,
  Process,
  Status,
  TaskInfo,
  Tasks,
  Unavailable,
  params_model,
)

from .binding import LocalBinding
from .cells import DurableCell, attempt_cells
from .durable import DurableStates, MemoryStates
from .streams import LocalPublisher
from .control import Action, LocalTasks, coerce_params
from .events import Events, Tap
from .graph import Graph, Launch, class_cycle, resolve_targets
from .logging import AttemptLogHandler, LogEntry
from .stopping import cascade, lose, schedule_unneeded, stop_layers, stop_task
from .supervisor import supervise
from .task import Attempt, Key, Task, enter_attempt, key_str, now

if TYPE_CHECKING:
  from tribulnation.sdk import TradingMarkets

ParamsT = TypeVar('ParamsT', bound=BaseParams)
ProcessT = TypeVar('ProcessT', bound='Process[Any]')


@dataclass(eq=False)
class Runtime:
  """Runs processes as tasks in the current event loop.

  Examples:
    ```python
    async with Runtime(sdk) as runtime:
      await runtime.start(Maker, 'solana', MakerParams(maker='dydx:perp:SOL-USD'))
      await runtime.wait()
    ```
  """

  sdk: 'TradingMarkets'
  waiting_timeout: float = 30.0
  """Seconds an attempt may wait for its requirements before failing as an error
  (docs: internals/task-lifecycle.md#waiting)."""
  auto_stop_grace: float = 30.0
  """Default seconds before stopping an unneeded auto-started task, for processes
  that don't set `unneeded_grace` (docs: concepts/supervision.md#auto-stop)."""
  log_level: int = logging.INFO
  """Level of the loggers the runtime owns: every process's `self.log`, and
  `tribulnation.engine`. Root and other loggers keep the app's configuration."""
  durable: DurableStates = field(default_factory=MemoryStates)
  """Where durable States keep their values (docs: concepts/processes.md#durable-states):
  memory by default, for the runtime's lifetime (e.g. in the simulator);
  `TaskStates` on `engine.db` under `tn engine run`."""
  processes: dict[str, type[Process[Any]]] = field(default_factory=dict)
  tasks: dict[Key, Task] = field(default_factory=dict)
  events: Events = field(default_factory=Events)
  """Handlers for status changes, logs and control actions."""
  closing: bool = False
  clock: 'Clock | None' = None
  """Metrics time: `mono()` for durations, `wall()` for windows; a
  `ManualClock` in tests. It becomes this OS process's `registry.clock`; None keeps the current one."""
  graph: Graph = field(init=False)
  log_handler: AttemptLogHandler = field(init=False)
  logger_levels: dict[str, int] = field(default_factory=dict, init=False)
  """Levels of the loggers set to `log_level`, as they were, to restore on exit."""

  def __post_init__(self):
    self.graph = Graph(self.tasks, lose)
    if self.clock is not None:
      metrics_registry.clock = self.clock
    self.log_handler = AttemptLogHandler(self.emit_log)

  async def __aenter__(self):
    self.own_logger('tribulnation.engine')
    logging.getLogger().addHandler(self.log_handler)
    return self

  async def __aexit__(
    self,
    exc_type: type[BaseException] | None,
    exc: BaseException | None,
    tb: TracebackType | None,
  ):
    try:
      await self.shutdown()
    finally:
      logging.getLogger().removeHandler(self.log_handler)
      for name, level in self.logger_levels.items():
        logging.getLogger(name).setLevel(level)
      self.logger_levels.clear()

  def own_logger(self, name: str, /) -> logging.Logger:
    """A logger the runtime owns, set to `log_level`."""
    owned = logging.getLogger(name)
    if name not in self.logger_levels:
      self.logger_levels[name] = owned.level
      owned.setLevel(self.log_level)
    return owned

  # Registry

  def register(self, process: type[Process[Any]], /):
    """Make a process known by name, with the processes it requires.

    Raises:
      ValueError: if another process already has its name.
      DependencyCycle: if its requirements loop back to a process.
    """
    existing = self.processes.get(process.name)
    if existing is process:
      return
    if existing is not None:
      raise ValueError(f'duplicate process name {process.name!r}')
    params_model(process)
    check_constructible(process)
    if (cycle := class_cycle(process)) is not None:
      raise DependencyCycle(cycle)
    self.processes[process.name] = process
    self.own_logger(process_logger_name(process))
    for requirement in process.members.requirements.values():
      self.register(requirement.target)

  def process(self, name: str, /) -> type[Process[Any]]:
    """A registered process by name, e.g. for the API and CLI.

    Raises:
      KeyError: if no process has that name.
    """
    return self.processes[name]

  # Control plane

  async def start(
    self,
    process: type[Process[ParamsT]],
    id: str,
    params: ParamsT | Mapping[str, Any] | None = None,
    /,
    *,
    actor: str = 'api',
  ) -> TaskInfo[ParamsT]:
    """Start a task, auto-starting the dependencies it can.

    Args:
      process: The process to run.
      id: Task id.
      params: The params model, raw fields to validate, or `None` for defaults.
      actor: Who is acting, for attribution.

    Raises:
      AlreadyRunning: if the key is active.
      UnmetDependency: if a required task is missing and can't be auto-started.
      ParamsConflict: if a requirement asks for other params than a task has.
      DependencyCycle: if the process's requirements form a cycle.
    """
    return self.launch(process, id, params, actor=actor, action='start')

  async def stop(self, process: type[Process[Any]], id: str, /, *, actor: str = 'api'):
    """Stop a task, after every task that requires it (docs: concepts/supervision.md#stops).

    Dependents stop first, layer by layer, with reason `'requested'`; each stop
    is attributed to `actor`. Waits until all have finished, cleanup included.
    A second stop while one is in progress waits for the first.
    """
    task = self.tasks.get(Key(process.name, id))
    if task is None or not task.active:
      return
    self.events.record('stop', task, actor)
    if task.stopper is None:
      task.stopper = asyncio.create_task(
        cascade(self, task, actor), name=f'{key_str(task.key)}:stop', context=Context()
      )
    await asyncio.shield(task.stopper)

  async def restart(
    self,
    process: type[Process[ParamsT]],
    id: str,
    params: ParamsT | Mapping[str, Any] | None = None,
    /,
    *,
    actor: str = 'api',
  ) -> TaskInfo[ParamsT]:
    """Stop a task if active, then start it with new params or its current ones.

    Its dependents aren't stopped: they lose it, and recover once it holds again.
    """
    key = Key(process.name, id)
    task = self.tasks.get(key)
    current_params = None if task is None else task.params
    new_params = coerce_params(process, current_params if params is None else params)
    if task is not None and task.active:
      self.graph.plan(process, key, resolve_targets(process, id, new_params))
      self.graph.reserved.add(key)
      try:
        await stop_task(self, task, 'requested')
      finally:
        self.graph.reserved.discard(key)
    return self.launch(process, id, new_params, actor=actor, action='restart')

  def get(
    self, process: type[Process[ParamsT]], id: str, /
  ) -> TaskInfo[ParamsT] | None:
    """Lifecycle snapshot of a task, if it exists."""
    task = self.tasks.get(Key(process.name, id))
    return None if task is None else typed_info(process, task)

  def list(self) -> list[TaskInfo]:
    """Lifecycle snapshots of every task."""
    return [task.info() for task in self.tasks.values() if not task.replica]

  def tasks_for(self, actor: str, /) -> Tasks:
    """The control plane, attributed to `actor`."""
    return LocalTasks(self, actor)

  async def wait(self):
    """Wait until every task has finished."""
    while pending := [
      task.supervisor
      for task in self.tasks.values()
      if task.supervisor is not None and not task.supervisor.done()
    ]:
      await asyncio.wait(pending)

  def stuck(self) -> Sequence[Task]:
    """Tasks whose abandoned run is still running: it ignored every cancellation."""
    return [
      task
      for task in self.tasks.values()
      if task.attempt is not None and task.attempt.stuck
    ]

  async def shutdown(self):
    """Stop every task, dependents before what they require (docs: concepts/supervision.md#stops)."""
    self.closing = True
    for task in self.tasks.values():
      if task.unneeded is not None:
        task.unneeded.cancel()
    own = [task for task in self.tasks.values() if not task.replica]
    await stop_layers(self, own, 'shutdown')

  # Starting

  def launch(
    self,
    process: type[Process[ParamsT]],
    id: str,
    params: BaseParams | Mapping[str, Any] | None,
    *,
    actor: str,
    action: Action,
  ) -> TaskInfo[ParamsT]:
    """Check, plan and start a task with its auto-started dependencies."""
    if self.closing:
      raise ControlError('the runtime is shutting down')
    self.register(process)
    validated = coerce_params(process, params)
    key = Key(process.name, id)
    self.ensure_free(key)
    targets = resolve_targets(process, id, validated)
    self.auto_start(self.graph.plan(process, key, targets), actor=key_str(key))
    task = self.spawn(process, id, validated, explicit=True)
    self.events.record(action, task, actor)
    return typed_info(process, task)

  async def replan(self, attempt: Attempt, /):
    """Auto-start the attempt's inactive requirements, each at most once (docs: concepts/requirements.md#auto-start-and-auto-stop).

    Skipped once the runtime is closing or the task was asked to stop. Here it
    plans and starts synchronously; a worker asks the coordinator (docs: internals/workers.md#starting-across-workers).

    Raises:
      ControlError: if planning fails; the attempt then fails as an error.
    """
    task = attempt.task
    if self.closing or task.stop_requested is not None:
      return
    launches = self.graph.plan(
      task.process, task.key, task.targets, skip=attempt.launched
    )
    self.auto_start(launches, actor=key_str(task.key))
    attempt.launched.update(key for _, key, _ in launches)

  def auto_start(self, launches: Sequence[Launch], /, *, actor: str):
    """Start planned dependencies, attributed to `actor`, once every key is free."""
    for _, key, _ in launches:
      self.ensure_free(key)
    for target, key, params in launches:
      self.spawn(target, key.id, params, explicit=False)
      self.events.record('auto-start', self.tasks[key], actor)

  def ensure_free(self, key: Key, /):
    """Raise `AlreadyRunning` unless `key` can start now."""
    task = self.tasks.get(key)
    if task is None:
      return
    if task.active:
      raise AlreadyRunning(f'{key_str(key)} is {task.status}')
    if (blocked := task.blocked) is not None:
      raise AlreadyRunning(f'{key_str(key)} {blocked}')

  def spawn(
    self, process: type[Process[Any]], id: str, params: BaseParams, *, explicit: bool
  ) -> Task:
    """Create the task record and its supervisor."""
    task = Task(process, id, params, resolve_targets(process, id, params), explicit)
    for _, target_key, _ in task.targets.values():
      if (target := self.tasks.get(target_key)) is not None:
        target.grace = max(target.grace, process.restart.longest_delay)
        if target.unneeded is not None:
          target.unneeded.cancel()
          target.unneeded = None
    self.tasks[task.key] = task
    self.events.status(task)
    task.supervisor = asyncio.create_task(
      supervise(self, task), name=f'{key_str(task.key)}:supervisor', context=Context()
    )
    return task

  def new_attempt(self, task: Task, *, recovering: bool) -> Attempt:
    """A fresh attempt with default (or stored durable) States and a new instance; becomes current.

    Derived values are computed from the defaults; if one raises, the
    supervisor fails the task.
    """
    task.attempts += 1
    if not recovering:
      task.policy_attempts += 1
    attempt = Attempt(task, task.attempts)
    task.attempt = attempt
    task.started_at = now()
    task.stopped_at = None
    enter_attempt(attempt)
    members = task.process.members
    attempt.cells = attempt_cells(
      members.states,
      process=task.process.__name__,
      key=task.key,
      durable=self.durable,
    )
    for name, cell in attempt.cells.items():
      cell.listeners.append(partial(self.updated, attempt, name))
      self.events.state(attempt, name)
    self.events.attempt(attempt)
    attempt.publishers = {name: LocalPublisher() for name in members.streams}
    for name, stream in members.streams.items():
      if stream.ui:
        attempt.publishers[name].attach(Tap(self.events, attempt, name))
    binding = LocalBinding(attempt, self.tasks_for(key_str(task.key)))
    attempt.instance = construct(
      task.process,
      sdk=self.sdk,
      log=self.own_logger(process_logger_name(task.process)),
      params=task.params,
      binding=binding,
    )
    self.set_status(task, 'starting')
    return attempt

  # Stopping

  # Attempt transitions, called by the supervisor

  def left_running(self, attempt: Attempt, /):
    """The run ended: dependents lose this attempt, and cleanup begins."""
    self.set_status(attempt.task, 'stopping')
    self.graph.ended(attempt)

  def released(self, attempt: Attempt, /):
    """Cleanup ended: release the attempt's own requirements and subscribers, and stop storing its durable States."""
    self.graph.release(attempt)
    for cell in attempt.cells.values():
      if isinstance(cell, DurableCell):
        cell.released = True
    if not attempt.task.replica:
      metrics_registry.end(key_str(attempt.task.key))
    error = Unavailable(f'{attempt.label} ended')
    for publisher in attempt.publishers.values():
      publisher.close(error)

  def finish(self, task: Task, status: Status, /):
    """The task is done; schedule auto-stops of what it required."""
    task.stopped_at = now()
    self.set_status(task, status)
    for _, target_key, _ in task.targets.values():
      schedule_unneeded(self, target_key)

  # Notifications

  def updated(self, attempt: Attempt, name: str, /):
    """State or Derived value `name` of `attempt` changed: reevaluate dependents, wake waiters, tell handlers.

    A replica's update only reaches this worker's dependents: handlers hear of
    it from the worker that runs it.
    """
    self.graph.updated(attempt)
    self.events.notify()
    task = attempt.task
    if not task.replica and self.tasks.get(task.key) is task:
      self.events.state(attempt, name)
      self.events.update(attempt, name)

  def set_status(self, task: Task, status: Status, /):
    """Change a task's status and notify, if it changed."""
    if task.status == status:
      return
    task.status = status
    if self.tasks.get(task.key) is task:
      self.graph.changed(task.key)
    if task.replica:
      self.events.notify()
    else:
      self.events.status(task)

  def emit_log(self, attempt: Attempt, entry: LogEntry, /):
    """Forward a record from one of this runtime's attempts."""
    task = attempt.task
    if not task.replica and self.tasks.get(task.key) is task:
      self.events.log(entry)


def typed_info(process: type[Process[ParamsT]], task: Task, /) -> TaskInfo[ParamsT]:
  """`task.info()`, typed by its process: its params were validated against that model."""
  return cast(TaskInfo[ParamsT], task.info())


def process_logger_name(process: type[Process[Any]], /) -> str:
  """Name of a process's `self.log`: its module and qualified class name."""
  return f'{process.__module__}.{process.__qualname__}'


def construct(
  process: type[ProcessT],
  /,
  *,
  sdk: 'TradingMarkets',
  log: logging.Logger,
  params: BaseParams,
  binding: LocalBinding,
) -> ProcessT:
  """A new instance: its injected attributes set first, then `__init__()` with no arguments."""
  instance = process.__new__(process)
  # `object.__setattr__`, so frozen dataclass processes work too
  object.__setattr__(instance, 'sdk', sdk)
  object.__setattr__(instance, 'log', log)
  object.__setattr__(instance, 'params', params)
  object.__setattr__(instance, 'binding', binding)
  instance.__init__()
  return instance


def check_constructible(process: type[Process[Any]], /):
  """Raise `TypeError` unless `process` can be constructed with no arguments."""
  try:
    signature = inspect.signature(process)
  except (TypeError, ValueError):
    return
  required = [
    name
    for name, param in signature.parameters.items()
    if param.default is param.empty
    and param.kind not in (param.VAR_POSITIONAL, param.VAR_KEYWORD)
  ]
  if required:
    raise TypeError(
      f'{process.__name__} must be constructible with no arguments, but requires '
      f'{", ".join(required)}; give them defaults, or use field(init=False)'
    )
