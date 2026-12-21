"""The coordinator: the single authority over the tasks of a multi-worker engine (docs: internals/workers.md#starting-across-workers).

With `[daemon] workers = N`, tasks run on N worker processes (`pool`), each
with its own event loop, and the manager process coordinates them instead of
running tasks. The coordinator owns every task's identity and record: it plans
starts and auto-starts against the whole engine, places each new task on a
worker (`placement`), routes every control action, stops dependents before
what they require across workers, auto-stops unneeded tasks, and turns the
workers' reports into the same events a single-process `Runtime` emits, for
the store and the API.

A worker that exits takes its tasks with it: they end as `error`, their
dependents on other workers lose them, and the dependents' recovery
auto-starts what can be auto-started on the surviving workers. The worker is
relaunched, but the tasks it ran aren't restarted for it.
"""

from typing_extensions import Any, Callable, Mapping, Sequence, TypeVar, cast
from contextvars import Context
from dataclasses import dataclass, field
from functools import partial
from types import TracebackType
import asyncio
import logging
import sys

from tribulnation.engine.process import (
  BaseParams,
  DependencyCycle,
  Process,
  TaskInfo,
  params_model,
)
from tribulnation.engine.runtime import (
  Attempt,
  Events,
  Key,
  LogEntry,
  StateUpdate,
  StreamUpdate,
  Task,
)
from tribulnation.engine.runtime.cells import Cell
from tribulnation.engine.runtime.control import coerce_params
from tribulnation.engine.runtime.graph import Graph, class_cycle, resolve_targets
from tribulnation.engine.runtime.runtime import check_constructible
from tribulnation.engine.runtime.stopping import stop_layers
from tribulnation.engine.runtime.task import key_str, now

from .control import target
from .pool import Command, Pool, Slot
from .protocol import ConnectionLost
from .starting import launch, replan
from .stopping import cascade, finished, stop_task

logger = logging.getLogger(__name__)

ParamsT = TypeVar('ParamsT', bound=BaseParams)


@dataclass(eq=False)
class Coordinator:
  """Runs tasks on worker processes; to the manager it is what a `Runtime` is.

  Args:
    workers: How many worker processes to run.
    path: The coordinator's Unix socket; workers' sockets are derived from it.
    command: The command line that starts a worker.
    waiting_timeout: As `Runtime.waiting_timeout`, for every worker.
    auto_stop_grace: As `Runtime.auto_stop_grace`.
    log_level: As `Runtime.log_level`, for every worker.
    start_timeout: Seconds every worker has to start and be ready.

  Examples:
    ```python
    async with Coordinator(4, '/tmp/engine.sock', command) as coordinator:
      await coordinator.start(Maker, 'solana', MakerParams(maker='dydx:perp:SOL-USD'))
    ```
  """

  workers: int
  path: str
  command: Command
  waiting_timeout: float = 30.0
  auto_stop_grace: float = 30.0
  log_level: int = logging.INFO
  start_timeout: float = 60.0
  processes: dict[str, type[Process[Any]]] = field(default_factory=dict)
  targets: dict[str, str] = field(default_factory=dict)
  """Import target of each process, `module:Class`, for workers to load."""
  tasks: dict[Key, Task] = field(default_factory=dict)
  """The record of every task key, in its latest start."""
  events: Events = field(default_factory=Events)
  closing: bool = False
  graph: Graph = field(init=False)
  pool: Pool = field(init=False)
  blocked: dict[Key, tuple[int, str]] = field(default_factory=dict)
  """Finished keys that can't start yet, with the worker and reason."""
  metrics_handlers: list[Callable[[str, float, list[Any]], None]] = field(
    default_factory=list
  )
  """Called with each worker's metrics frame: process (`w<N>`), wall time, rows."""

  def __post_init__(self):
    self.graph = Graph(self.tasks, lambda edge: None)
    self.pool = Pool(
      self.workers, self.path, self.command, self, start_timeout=self.start_timeout
    )

  async def __aenter__(self):
    await self.pool.start()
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
      await self.pool.close()

  # Registry

  def register(self, process: type[Process[Any]], /):
    """Make a process known by name, with the processes it requires, here and on every worker.

    Raises:
      ValueError: if another process already has its name.
      TypeError: if workers can't import it: it isn't defined at the top level
        of a module.
      DependencyCycle: if its requirements loop back to a process.
    """
    existing = self.processes.get(process.name)
    if existing is process:
      return
    if existing is not None:
      raise ValueError(f'duplicate process name {process.name!r}')
    if process.__module__ == '__main__' or '.' in process.__qualname__:
      raise TypeError(
        f'{process.__qualname__} must be defined at the top level of a module, '
        'for workers to import it'
      )
    params_model(process)
    check_constructible(process)
    if (cycle := class_cycle(process)) is not None:
      raise DependencyCycle(cycle)
    self.processes[process.name] = process
    self.targets[process.name] = target(process)
    self.pool.broadcast('load', [self.targets[process.name]], list(sys.path))
    for requirement in process.members.requirements.values():
      self.register(requirement.target)

  def process(self, name: str, /) -> type[Process[Any]]:
    """A registered process by name.

    Raises:
      KeyError: if no process has that name.
    """
    return self.processes[name]

  def imported(self, import_target: str, /) -> type[Process[Any]]:
    """The process at a `module:Class` target, registered: a task named it."""
    from tribulnation.engine.manager.loader import load_process

    [process] = load_process(import_target)
    self.register(process)
    return process

  # Control plane

  async def start(
    self,
    process: type[Process[ParamsT]],
    id: str,
    params: ParamsT | Mapping[str, Any] | None = None,
    /,
    *,
    actor: str = 'api',
    worker: int | None = None,
  ) -> TaskInfo[ParamsT]:
    """Start a task on a worker, auto-starting the dependencies it can.

    Args:
      process: The process to run.
      id: Task id.
      params: The params model, raw fields to validate, or `None` for defaults.
      actor: Who is acting, for attribution.
      worker: Run it, and what it colocates with, on this worker; by default
        where placement puts it.

    Raises:
      AlreadyRunning: if the key is active.
      UnmetDependency: if a required task is missing and can't be auto-started.
      ParamsConflict: if a requirement asks for other params than a task has.
      PlacementConflict: if it must share a worker with tasks on different ones.
      DependencyCycle: if the process's requirements form a cycle.
    """
    return await launch(
      self, process, id, params, actor=actor, action='start', worker=worker
    )

  async def stop(self, process: type[Process[Any]], id: str, /, *, actor: str = 'api'):
    """Stop a task, after every task that requires it, on any worker (docs: internals/workers.md#stops-and-loss)."""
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
    It goes back to the worker of the dependents it colocates with, if any run.
    """
    self.register(process)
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
    return await launch(self, process, id, new_params, actor=actor, action='restart')

  def get(
    self, process: type[Process[ParamsT]], id: str, /
  ) -> TaskInfo[ParamsT] | None:
    """Lifecycle snapshot of a task, if it exists."""
    task = self.tasks.get(Key(process.name, id))
    return None if task is None else cast(TaskInfo[ParamsT], task.info())

  def list(self) -> list[TaskInfo]:
    """Lifecycle snapshots of every task."""
    return [task.info() for task in self.tasks.values()]

  def stuck(self) -> Sequence[Task]:
    """Always empty: a worker with a stuck run exits on its own."""
    return []

  async def shutdown(self):
    """Stop every task, dependents before what they require, across workers (docs: internals/workers.md#stops-and-loss)."""
    self.closing = True
    for task in self.tasks.values():
      if task.unneeded is not None:
        task.unneeded.cancel()
    stop = partial(stop_task, self)
    await stop_layers(None, list(self.tasks.values()), 'shutdown', stop=stop)

  # Reports from workers

  def failed(self, task: Task, error: BaseException, /):
    """A task that couldn't start, or whose worker is gone, ends as an error."""
    if not task.active or self.tasks.get(task.key) is not task:
      return
    task.error = f'{type(error).__name__}: {error}'
    task.stop_reason = 'error'
    task.stopped_at = now()
    task.status = 'error'
    self.changed(task)
    finished(self, task)

  def changed(self, task: Task, /):
    """A record changed: tell the handlers and every worker."""
    self.events.status(task)
    self.pool.broadcast('directory', task.key, task.info(), task.worker)

  def reported(self, slot: Slot, info: TaskInfo, /):
    """A worker's task changed status."""
    key = Key(info.process, info.id)
    task = self.tasks.get(key)
    if task is None or task.worker != slot.index or not task.active:
      return
    if (info.status, info.attempt) == (task.status, task.attempts):
      return
    task.status = info.status
    task.attempts = info.attempt
    task.stop_reason = info.stop_reason
    task.error, task.traceback = info.error, info.traceback
    task.started_at, task.stopped_at = info.started_at, info.stopped_at
    if info.attempt >= 1 and (
      task.attempt is None or task.attempt.number != info.attempt
    ):
      task.attempt = Attempt(task, info.attempt)
    self.changed(task)
    if not task.active:
      finished(self, task)

  def logged(self, slot: Slot, row: tuple[Any, ...], /):
    """A log record of a worker's task."""
    ts, process, id, attempt, level, name, msg = row
    task = self.tasks.get(Key(process, id))
    if task is not None and task.worker == slot.index:
      self.events.log(
        LogEntry(
          ts=ts,
          process=process,
          id=id,
          attempt=attempt,
          level=level,
          logger=name,
          msg=msg,
        )
      )

  def states(self, slot: Slot, rows: Sequence[tuple[Any, ...]], /):
    """Latest dashboard State values of a worker's tasks."""
    for process, id, number, name, value, updated_at in rows:
      task = self.tasks.get(Key(process, id))
      if task is None or task.worker != slot.index:
        continue
      attempt = task.attempt
      if attempt is None or attempt.number < number:
        attempt = task.attempt = Attempt(task, number)
      elif attempt.number > number:
        continue
      if (cell := attempt.cells.get(name)) is None:
        attempt.cells[name] = Cell[Any](value, updated_at)
      else:
        cell.value, cell.updated_at = value, updated_at
      self.events.publish_state(
        StateUpdate(
          process=process,
          id=id,
          attempt=number,
          name=name,
          value=value,
          updated_at=updated_at,
        )
      )

  def streams(self, slot: Slot, rows: Sequence[tuple[Any, ...]], /):
    """Events of `ui` Streams of a worker's tasks, in order."""
    for process, id, attempt, name, event, ts in rows:
      task = self.tasks.get(Key(process, id))
      if task is not None and task.worker == slot.index:
        self.events.publish_stream(
          StreamUpdate(
            process=process, id=id, attempt=attempt, name=name, event=event, ts=ts
          )
        )

  # Workers (`Handler`)

  def welcome(self, slot: Slot, /) -> dict[str, Any]:
    """What a worker that said hello needs: processes, directory and settings."""
    return {
      'sys_path': list(sys.path),
      'targets': list(self.targets.values()),
      'directory': [
        (task.key, task.info(), task.worker) for task in self.tasks.values()
      ],
      'waiting_timeout': self.waiting_timeout,
      'log_level': self.log_level,
    }

  def received(self, slot: Slot, message: tuple[Any, ...], /):
    """A message from a worker."""
    kind = message[0]
    if kind == 'log':
      self.logged(slot, message[1])
    elif kind == 'status':
      self.reported(slot, message[1])
    elif kind == 'states':
      self.states(slot, message[1])
    elif kind == 'streams':
      self.streams(slot, message[1])
    elif kind == 'metrics':
      _, ts, rows = message
      for handler in list(self.metrics_handlers):
        try:
          handler(f'w{slot.index}', ts, rows)
        except Exception:
          logger.exception('metrics handler %r failed', handler)
    elif kind == 'blocked':
      _, key, reason = message
      if reason is not None:
        self.blocked[key] = (slot.index, reason)
      elif self.blocked.get(key, (None,))[0] == slot.index:
        del self.blocked[key]

  async def serve(self, slot: Slot, op: str, args: tuple[Any, ...], /) -> Any:
    """A request from a worker: a replan, or a control action of one of its tasks."""
    if op == 'replan':
      key, _, launched = args
      return await replan(self, slot, key, launched)
    import_target, id, params, actor = args
    process = self.imported(import_target)
    if op == 'start':
      return await self.start(process, id, params, actor=actor)
    elif op == 'stop':
      return await self.stop(process, id, actor=actor)
    elif op == 'restart':
      return await self.restart(process, id, params, actor=actor)
    raise ValueError(f'unknown request {op!r}')

  def lost(self, slot: Slot, reason: str, /):
    """A worker's process exited: its tasks end as errors, and what they blocked is free."""
    for key, (worker, _) in list(self.blocked.items()):
      if worker == slot.index:
        del self.blocked[key]
    error = ConnectionLost(reason)
    for task in list(self.tasks.values()):
      if task.worker == slot.index and task.active:
        self.failed(task, error)
