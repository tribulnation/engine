"""A worker: one OS process with its own event loop, running the tasks the coordinator places on it (docs: internals/workers.md).

A worker's runtime supervises its tasks' attempts as a single-process runtime
does: restart policies, waiting for requirements, dependency loss, cleanup.
What needs the whole engine goes to the coordinator: starts, stops and
restarts from processes (`self.tasks`), and the auto-starts each attempt plans.
Requirements on tasks of other workers bind to replicas (`replicas`), and
this worker serves its own tasks to the others (`serving`).

Messages to the coordinator, besides requests:

1. `('status', info)`: a task's status changed (`TaskInfo`).
2. `('blocked', key, reason)`: a finished task's key can't start again yet
   (late cleanup, or a run that ignored its stop), or `None` once it can.
3. `('log', (ts, process, id, attempt, level, logger, msg))`: a task's log record.
4. `('states', [(process, id, attempt, name, value, updated_at), ...])`: the
   latest values of dashboard States, at most every `state_interval`.
5. `('ready',)`: serving the other workers; tasks may be placed here.

Requests to it: `('hello', index, incarnation, pid, version)`, answered with
everything it needs to start; `('start' | 'stop' | 'restart', target, id,
params, actor)` from `self.tasks`, with the process as an import target, since
the coordinator may not know it yet; `('replan', key, attempt, launched)`.

From the coordinator: `('directory', key, info, worker)`, every change of every
task; `('load', targets, sys_path)`, processes to import, with the
coordinator's import path, since a target loaded from a file put its folder
there; `('exit',)`, once every task
stopped; and the requests `('spawn', process, id, params, explicit)` and
`('stop', key, reason)`.
"""

from typing_extensions import Any, Mapping, cast
from dataclasses import dataclass, field
import asyncio
import contextlib
import logging
import os
import sys

from tribulnation.engine.metrics.registry import Flusher, registry
from tribulnation.engine.process import (
  BaseParams,
  Process,
  Status,
  StopReason,
  TaskInfo,
  Tasks,
)
from tribulnation.engine.runtime import (
  Attempt,
  Key,
  LogEntry,
  Runtime,
  Task,
)
from tribulnation.engine.runtime.durable import DurableStates
from tribulnation.engine.runtime.stopping import stop_task
from tribulnation.engine.runtime.task import now

from .control import ENGINE_VERSION, Directory, RemoteTasks
from .forwarding import StateForwarder, StreamForwarder
from .protocol import Connection, connect
from .replicas import Replicas
from .serving import Serving

METRICS_BACKLOG = 8 << 20
"""Bytes queued to the coordinator past which a metrics frame is skipped (its deltas carry over)."""

logger = logging.getLogger(__name__)


def extend_path(path: list[str], /):
  """Put the coordinator's import path entries this process lacks first, in order."""
  for entry in reversed(path):
    if entry not in sys.path:
      sys.path.insert(0, entry)


@dataclass(eq=False)
class WorkerRuntime(Runtime):
  """The runtime of one worker: planning and control belong to the coordinator.

  Tasks start and stop when the coordinator says so (`spawn`, `stop_task`),
  never on their own: no auto-start, auto-stop or cascade happens here.
  """

  link: Connection | None = None
  """The connection to the coordinator, once connected."""
  directory: Directory = field(default_factory=Directory)
  replicas: Replicas | None = None

  def connection(self) -> Connection:
    """The connection to the coordinator.

    Raises:
      RuntimeError: before the worker connected.
    """
    if self.link is None:
      raise RuntimeError('the worker is not connected to the coordinator')
    return self.link

  def tasks_for(self, actor: str, /) -> Tasks:
    """The control plane, attributed to `actor`: the coordinator's."""
    return RemoteTasks(self.connection(), self.directory, actor)

  async def replan(self, attempt: Attempt, /):
    """Ask the coordinator to auto-start the attempt's inactive requirements.

    Skipped while every requirement is active, here or on another worker as
    far as the directory knows: a stale entry only delays the request to the
    attempt's next check.

    Raises:
      ControlError: if planning fails; the attempt then fails as an error.
    """
    task = attempt.task
    if self.closing or task.stop_requested is not None:
      return
    if all(self.active(key) for _, key, _ in task.targets.values()):
      return
    launched: list[Key] = await self.connection().request(
      'replan', task.key, attempt.number, list(attempt.launched)
    )
    attempt.launched.update(launched)

  def active(self, key: Key, /) -> bool:
    """Whether a task runs on `key`, here or, per the directory, on another worker."""
    task = self.tasks.get(key)
    if task is not None and not task.replica:
      return task.active
    return self.directory.locate(key) is not None

  def spawn(
    self, process: type[Process[Any]], id: str, params: BaseParams, *, explicit: bool
  ) -> Task:
    """Create the task record and its supervisor, ending any replica of its key."""
    if self.replicas is not None:
      self.replicas.release(Key(process.name, id))
    self.ensure_free(Key(process.name, id))
    task = super().spawn(process, id, params, explicit=explicit)
    if self.replicas is not None:
      self.replicas.sync()
    return task

  def finish(self, task: Task, status: Status, /):
    """The task is done: report it, and when its key can start again.

    What it required isn't stopped here: the coordinator decides, knowing
    every worker's tasks.
    """
    task.stopped_at = now()
    self.set_status(task, status)
    if self.replicas is not None:
      self.replicas.sync()
    if (blocked := task.blocked) is None:
      return
    self.report_blocked(task, blocked)
    pending: list[asyncio.Future[Any]] = []
    if task.late_cleanup is not None and not task.late_cleanup.done():
      pending.append(task.late_cleanup)
    if task.attempt is not None and task.attempt.stuck and task.attempt.run is not None:
      pending.append(task.attempt.run)
    for future in pending:
      future.add_done_callback(lambda _: self.report_blocked(task, task.blocked))

  def report_blocked(self, task: Task, reason: str | None, /):
    """Tell the coordinator whether a finished task's key can start again."""
    if self.link is not None and self.tasks.get(task.key) is task:
      self.link.send('blocked', task.key, reason)


@dataclass(eq=False)
class Worker:
  """One worker process: its runtime, served to the coordinator and the other workers.

  Args:
    sdk: Venue access for the tasks: a gateway client.
    index: This worker's index.
    incarnation: Which launch of this worker this is.
    durable: Where its tasks' durable States keep their values: the engine database.
  """

  sdk: Any
  index: int
  incarnation: int
  durable: DurableStates
  runtime: WorkerRuntime | None = None
  link: Connection = field(init=False)
  exiting: asyncio.Event = field(default_factory=asyncio.Event)
  """Set once the coordinator says exit: every task was stopped."""

  def __post_init__(self):
    self.link = Connection('coordinator', self.received, self.serve)

  async def run(self, path: str):
    """Connect to the coordinator at `path` and serve it until it says exit or goes away.

    Losing the coordinator stops every task, with its cleanup: no task runs
    without the authority that placed it (docs: concepts/workers.md#when-a-worker-exits).
    """
    await connect(path, self.link)
    welcome = await self.link.request(
      'hello', self.index, self.incarnation, os.getpid(), ENGINE_VERSION
    )
    extend_path(welcome['sys_path'])
    runtime = self.runtime = WorkerRuntime(
      self.sdk,
      waiting_timeout=welcome['waiting_timeout'],
      log_level=welcome['log_level'],
      durable=self.durable,
      link=self.link,
    )
    for key, info, worker in welcome['directory']:
      runtime.directory.entries[key] = (info, worker)
    async with runtime:
      self.load(welcome['targets'])
      events = runtime.events
      events.change_handlers.append(self.status)
      events.log_handlers.append(self.log)
      events.state_handlers.append(StateForwarder(self.link).updated)
      events.stream_handlers.append(StreamForwarder(self.link).published)
      paths: Mapping[int, str] = welcome['paths']
      replicas = Replicas(runtime, self.index, paths, runtime.directory.locate)
      runtime.replicas = replicas
      registry.process = f'w{self.index}'
      metrics = (
        Flusher(
          lambda ts, rows: self.link.send('metrics', ts, rows),
          ready=lambda: self.link.backlog() < METRICS_BACKLOG,
        )
        if registry.enabled
        else contextlib.nullcontext()
      )
      try:
        async with metrics, Serving(runtime, paths[self.index]):
          self.link.send('ready')
          exiting = asyncio.ensure_future(self.exiting.wait())
          await asyncio.wait(
            {exiting, self.link.closed}, return_when=asyncio.FIRST_COMPLETED
          )
          exiting.cancel()
          if not self.exiting.is_set():
            logger.error('lost the coordinator: stopping every task')
          await runtime.shutdown()
      finally:
        runtime.replicas = None
        replicas.close()
    self.link.close()

  def connected(self) -> WorkerRuntime:
    """The runtime, once the coordinator welcomed this worker.

    Raises:
      RuntimeError: before that.
    """
    if self.runtime is None:
      raise RuntimeError('the coordinator has not welcomed this worker yet')
    return self.runtime

  def load(self, targets: list[str], /):
    """Import and register processes from `<module>:<Class>` targets."""
    from tribulnation.engine.manager.loader import load_process

    runtime = self.connected()
    for target in targets:
      for process in load_process(target):
        runtime.register(process)

  # Coordinator → worker

  def received(self, link: Connection, message: tuple[Any, ...], /):
    """A message from the coordinator."""
    kind = message[0]
    if kind == 'directory':
      _, key, info, worker = message
      runtime = self.connected()
      runtime.directory.entries[key] = (info, worker)
      if runtime.replicas is not None:
        runtime.replicas.sync()
      runtime.events.notify()  # a waiting attempt may now replan
    elif kind == 'load':
      _, targets, path = message
      extend_path(path)
      self.load(targets)
    elif kind == 'exit':
      self.exiting.set()

  async def serve(self, link: Connection, op: str, args: tuple[Any, ...], /) -> Any:
    """A request from the coordinator."""
    runtime = self.connected()
    if op == 'spawn':
      name, id, params, explicit = args
      runtime.spawn(runtime.process(name), id, params, explicit=explicit)
    elif op == 'stop':
      key, reason = cast(tuple[Key, StopReason], args)
      task = runtime.tasks.get(key)
      if task is not None and not task.replica and task.active:
        await stop_task(runtime, task, reason)
    else:
      raise ValueError(f'unknown request {op!r}')

  # Worker → coordinator

  def status(self, info: TaskInfo, /):
    """Change handler: report a task's status."""
    self.link.send('status', info)

  def log(self, entry: LogEntry, /):
    """Log handler: forward a task's log record."""
    self.link.send(
      'log',
      (
        entry.ts,
        entry.process,
        entry.id,
        entry.attempt,
        entry.level,
        entry.logger,
        entry.msg,
      ),
    )
