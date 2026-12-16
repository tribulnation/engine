"""The control plane as a worker's tasks see it: actions go to the coordinator (docs: internals/workers.md#starting-across-workers).

A process's `self.tasks` starts, stops and restarts tasks across the engine,
so on a worker those actions are requests to the coordinator, which owns every
task's identity. Reads (`get`, `list`) answer from the worker's directory: the
latest snapshot of every task, with its worker, as the coordinator broadcast it.
"""

from typing_extensions import Any, TypeVar, cast
from dataclasses import dataclass, field
from importlib.metadata import version

from tribulnation.engine.process import BaseParams, Process, TaskInfo
from tribulnation.engine.runtime import Key

from .protocol import Connection

ParamsT = TypeVar('ParamsT', bound=BaseParams)

ENGINE_VERSION = version('tribulnation-engine')
"""The installed engine version; the coordinator and its workers must match."""


def target(process: type[Process[Any]], /) -> str:
  """A process's import target, `module:Class`, for another process to load it."""
  return f'{process.__module__}:{process.__qualname__}'


@dataclass(eq=False)
class Directory:
  """Every task the coordinator knows, with its worker, as the coordinator last said."""

  entries: dict[Key, tuple[TaskInfo, int]] = field(default_factory=dict)

  def locate(self, key: Key, /) -> tuple[int, TaskInfo] | None:
    """The worker an active task runs on, and its snapshot; `None` if it isn't active."""
    entry = self.entries.get(key)
    if entry is not None and entry[0].status not in ('stopped', 'error'):
      return entry[1], entry[0]

  def get(self, key: Key, /) -> TaskInfo | None:
    """A task's snapshot, if it exists."""
    if (entry := self.entries.get(key)) is not None:
      return entry[0]

  def list(self) -> list[TaskInfo]:
    """Every task's snapshot."""
    return [info for info, _ in self.entries.values()]


@dataclass(frozen=True)
class RemoteTasks:
  """`Tasks` on a worker, attributed to `actor`.

  Processes are named by import target, since the coordinator may not have
  loaded them yet.
  """

  link: Connection
  """The connection to the coordinator."""
  directory: Directory
  actor: str

  async def start(
    self, process: type[Process[ParamsT]], id: str, params: ParamsT, /
  ) -> TaskInfo[ParamsT]:
    """Start a task, auto-starting the dependencies it can."""
    return await self.link.request('start', target(process), id, params, self.actor)

  async def stop(self, process: type[Process[Any]], id: str, /):
    """Stop every task that requires a task, then the task itself."""
    await self.link.request('stop', target(process), id, None, self.actor)

  async def restart(
    self,
    process: type[Process[ParamsT]],
    id: str,
    params: ParamsT | None = None,
    /,
  ) -> TaskInfo[ParamsT]:
    """Stop and start a task, with new params or its current ones."""
    return await self.link.request('restart', target(process), id, params, self.actor)

  def get(
    self, process: type[Process[ParamsT]], id: str, /
  ) -> TaskInfo[ParamsT] | None:
    """Lifecycle snapshot of a task, if it exists."""
    return cast('TaskInfo[ParamsT] | None', self.directory.get(Key(process.name, id)))

  def list(self) -> list[TaskInfo]:
    """Lifecycle snapshots of every task."""
    return self.directory.list()
