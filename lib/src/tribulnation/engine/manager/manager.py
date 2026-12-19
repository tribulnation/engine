"""The manager: a runtime with persistence, configured tasks and the HTTP API."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType

from typing_extensions import TYPE_CHECKING, Any, Self

from tribulnation.engine.config import DaemonConfig, EngineConfig
from tribulnation.engine.process import BaseParams, Process, TaskInfo
from tribulnation.engine.runtime import Runtime
from tribulnation.engine.stacks.model import task_key

from .loader import load_kinds, load_process
from .metrics_stacks import StackMetrics
from .metrics_tasks import ManagerMetrics
from .recorder import Recorder
from .stacks import Stacks
from .store import Store

if TYPE_CHECKING:
  from fastapi import APIRouter

  from tribulnation.engine.workers import Coordinator

ProcessRef = type[Process[Any]] | str
"""A process class, or the name of a registered one."""


@dataclass(eq=False)
class Manager:
  """Runs a runtime with its store: persists task changes, attempts and logs.

  The runtime runs every task in this process; a `Coordinator` runs them on
  worker processes instead (docs: concepts/workers.md#workers), behind the same interface.

  Examples:
    ```python
    async with Manager(Runtime(sdk), Store('engine.db'), config) as manager:
      await manager.start('dydx-maker', 'solana', {'maker': 'dydx:perp:SOL-USD'})
      await manager.serve('127.0.0.1', 3121)
    ```
  """

  runtime: 'Runtime | Coordinator'
  store: Store
  config: EngineConfig | None = None
  root: Path = field(default_factory=Path.cwd)
  """The config's directory: process files in `ProcessData.declaration` are relative to it."""
  recorder: Recorder = field(init=False)
  stacks: Stacks = field(init=False)
  """Named groups of desired tasks, planned, applied and reconciled."""
  metrics: ManagerMetrics = field(init=False)
  """Metrics storage and the live feed."""
  stack_metrics: StackMetrics = field(init=False)
  """The `stacks.status` gauge."""

  def __post_init__(self):
    daemon = DaemonConfig() if self.config is None else self.config.daemon
    self.recorder = Recorder(self.store, daemon.logs)
    self.stacks = Stacks(self.runtime, self.store, daemon.stacks)
    self.metrics = ManagerMetrics(
      daemon.metrics,
      str(self.store.path),
      lambda: self.processes,
      self.runtime,
      self.recorder,
    )
    self.stack_metrics = StackMetrics(self.stacks)

  async def __aenter__(self) -> Self:
    await self.store.__aenter__()
    try:
      await self.recorder.load()
      await self.runtime.__aenter__()
    except BaseException:
      await self.store.__aexit__(None, None, None)
      raise
    events = self.runtime.events
    events.change_handlers.append(self.recorder.changed)
    events.log_handlers.append(self.recorder.logged)
    self.recorder.start()
    try:
      await self.metrics.open()
      await self.stacks.open()
      self.stack_metrics.open()
      if self.config is not None:
        self.load(*self.config.processes)
        self.load_stacks(*self.config.engine.stacks)
        for task in self.config.tasks:
          await self.start(task.process, task.id, task.args, actor='config')
      # In the background: the API serves meanwhile, and `pause --all` through it wins.
      self.stacks.start_reapply()
    except BaseException as exc:
      await self.__aexit__(type(exc), exc, exc.__traceback__)
      raise
    return self

  async def __aexit__(
    self,
    exc_type: type[BaseException] | None,
    exc: BaseException | None,
    tb: TracebackType | None,
  ):
    events = self.runtime.events
    try:
      try:
        # Before shutdown, so stopping every task neither detaches nor drifts a stack.
        await self.stacks.close()
      finally:
        await self.runtime.__aexit__(exc_type, exc, tb)
    finally:
      events.change_handlers.remove(self.recorder.changed)
      events.log_handlers.remove(self.recorder.logged)
      try:
        try:
          self.stack_metrics.close()
          await self.metrics.close()
        finally:
          await self.recorder.stop()
      finally:
        await self.store.__aexit__(exc_type, exc, tb)

  # Registry

  @property
  def processes(self) -> dict[str, type[Process[Any]]]:
    """Registered processes by name."""
    return self.runtime.processes

  def register(self, *processes: type[Process[Any]]) -> Self:
    """Register processes with the runtime, with the processes they require."""
    for process in processes:
      self.runtime.register(process)
    return self

  def load(self, *targets: str) -> Self:
    """Import and register processes from `<module>:<Class>[,...]` targets."""
    for target in targets:
      self.register(*load_process(target))
    return self

  def load_stacks(self, *targets: str) -> Self:
    """Import and register stack kinds from `<module>:<Class>[,...]` targets.

    Raises:
      ValueError: if two classes have one kind.
    """
    for target in targets:
      load_kinds(target, self.stacks.kinds)
    return self

  def resolve(self, process: ProcessRef, /) -> type[Process[Any]]:
    """A process class, registering it, or a registered one by name.

    Raises:
      KeyError: if no process has that name.
    """
    if isinstance(process, str):
      return self.runtime.process(process)
    self.runtime.register(process)
    return process

  # Control plane

  async def start(
    self,
    process: ProcessRef,
    id: str,
    params: Mapping[str, Any] | BaseParams | None = None,
    *,
    actor: str = 'api',
  ) -> TaskInfo:
    """Start a task; see `Runtime.start`. While the re-apply on start runs, a
    start that went through makes it leave the task's stack alone (`Stacks.touching`).

    Raises:
      KeyError: if the process name is unknown.
      ControlError: if the runtime refuses the start.
      pydantic.ValidationError: if raw params don't validate.
      TypeError: if params are a model of another process.
    """
    resolved = self.resolve(process)
    async with self.stacks.touching(task_key(resolved.name, id)):
      return await self.runtime.start(resolved, id, params, actor=actor)

  async def stop(self, process: ProcessRef, id: str, *, actor: str = 'api'):
    """Stop a task and wait for its cleanup; a no-op if it isn't active.

    While the re-apply on start runs, it then leaves the task's stack alone, so
    it can't start the task again (`Stacks.touching`).

    Raises:
      KeyError: if the process name is unknown.
    """
    resolved = self.resolve(process)
    async with self.stacks.touching(task_key(resolved.name, id)):
      pass
    await self.runtime.stop(resolved, id, actor=actor)

  async def restart(
    self,
    process: ProcessRef,
    id: str,
    params: Mapping[str, Any] | BaseParams | None = None,
    *,
    actor: str = 'api',
  ) -> TaskInfo:
    """Stop a task if active, then start it with new params or its current ones.
    While the re-apply on start runs, a restart that went through makes it leave
    the task's stack alone (`Stacks.touching`).

    Raises:
      KeyError: if the process name is unknown.
      ControlError: if the runtime refuses the start.
      pydantic.ValidationError: if raw params don't validate.
    """
    resolved = self.resolve(process)
    async with self.stacks.touching(task_key(resolved.name, id)):
      return await self.runtime.restart(resolved, id, params, actor=actor)

  def active(self) -> list[TaskInfo]:
    """Snapshots of the tasks that haven't finished."""
    return [
      info for info in self.runtime.list() if info.status not in ('stopped', 'error')
    ]

  async def flush_store(self):
    """Wait until every queued task, attempt and log write is stored."""
    await self.recorder.flush()

  # HTTP

  async def serve(
    self,
    host: str = '127.0.0.1',
    port: int = 3121,
    *,
    sim: 'APIRouter | None' = None,
  ):
    """Serve the HTTP API and dashboard until cancelled, or until SIGINT/SIGTERM.

    A signal only ends this call: leaving the `Manager` context afterwards stops every
    task through its `shutdown`.

    Args:
      sim: The sim panel's routes, mounted at `/api/sim` (`tn engine sim` only).
    """
    import uvicorn

    from .api import manager_api
    from .server import Server

    # In-flight requests, e.g. a stop, mustn't hold the shutdown: tasks stop after.
    config = uvicorn.Config(
      manager_api(self, sim=sim), host=host, port=port, timeout_graceful_shutdown=2
    )
    server = Server(config)
    await server.serve()
