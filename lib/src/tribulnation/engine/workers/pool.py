"""A coordinator's worker processes: launching, connecting, losing and stopping them (docs: internals/workers.md, concepts/workers.md#when-a-worker-exits).

Each worker is a child process, in its own process group so a terminal's Ctrl-C
reaches only the coordinator, which stops tasks in order before the workers
exit. A worker connects to the coordinator's socket and says `hello` with its
index, incarnation and engine version; one of another version or an earlier
incarnation is refused. It's ready, and may get tasks, once it serves the
other workers.

A worker whose connection is lost is killed, and one that exits is relaunched
as a new incarnation once its process is gone, after a delay that grows with
consecutive exits. A worker that exits while the pool is starting fails the
start.
"""

from typing_extensions import Any, Callable, Protocol, Sequence
from contextvars import Context
from dataclasses import dataclass, field
from pathlib import Path
import asyncio
import contextlib
import logging
import os

from tribulnation.engine.event_loop import own_process_group
from tribulnation.engine.process import ControlError

from .control import ENGINE_VERSION
from .protocol import Connection

logger = logging.getLogger(__name__)

Command = Callable[[int, int], Sequence[str]]
"""The command line of a worker, from its index and incarnation."""

RELAUNCH_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0, 60.0)
"""Seconds before relaunching a worker that exited, by consecutive exits."""

EXIT_TIMEOUT = 10.0
"""Seconds workers have to exit once asked, before they're killed."""


@dataclass(eq=False)
class Slot:
  """One worker of the engine, across the processes that served as it."""

  index: int
  path: str
  """The worker's Unix socket, where other workers reach its tasks."""
  incarnation: int = 0
  """The current launch; a connection from an earlier one is refused."""
  process: asyncio.subprocess.Process | None = None
  link: Connection | None = None
  """The connection of the current incarnation, once it said hello."""
  ready: bool = False
  """Serving the other workers: tasks may be placed here."""
  exits: int = 0
  """Consecutive unexpected exits, for the relaunch delay."""
  monitor: 'asyncio.Task[None] | None' = None


class Handler(Protocol):
  """What the pool asks of, and tells, its coordinator."""

  def welcome(self, slot: Slot, /) -> dict[str, Any]:
    """What a worker that said hello needs to start serving."""
    ...

  def received(self, slot: Slot, message: tuple[Any, ...], /):
    """A message from a worker."""
    ...

  async def serve(self, slot: Slot, op: str, args: tuple[Any, ...], /) -> Any:
    """A request from a worker."""
    ...

  def lost(self, slot: Slot, reason: str, /):
    """A worker's process exited: its tasks are gone."""
    ...


@dataclass(eq=False)
class Pool:
  """The worker processes of a coordinator.

  Args:
    count: How many workers.
    path: The coordinator's Unix socket; workers' sockets are derived from it.
    command: The command line that starts a worker.
    handler: The coordinator.
    start_timeout: Seconds every worker has to start and be ready.
  """

  count: int
  path: str
  command: Command
  handler: Handler
  start_timeout: float = 60.0
  slots: dict[int, Slot] = field(default_factory=dict)
  links: dict[Connection, Slot] = field(default_factory=dict)
  server: asyncio.Server | None = None
  changed: asyncio.Event = field(default_factory=asyncio.Event)
  """Set whenever a worker becomes ready, or fails to start."""
  starting: bool = False
  failed_start: str | None = None
  """Why a worker exited while starting."""
  closing: bool = False

  def __post_init__(self):
    if self.count < 1:
      raise ValueError('a pool needs at least one worker')
    for index in range(self.count):
      self.slots[index] = Slot(index, worker_path(self.path, index))

  def load(self) -> dict[int, int]:
    """A zero count for each worker that may get tasks now, to add tasks to."""
    return {index: 0 for index, slot in self.slots.items() if slot.ready}

  def broadcast(self, *message: Any):
    """Send a message to every connected worker."""
    for slot in self.slots.values():
      if slot.link is not None:
        slot.link.send(*message)

  async def start(self):
    """Launch every worker and wait until all are ready.

    Raises:
      RuntimeError: if a worker exits while starting, or isn't ready within
        `start_timeout`; every worker is stopped first.
    """
    loop = asyncio.get_running_loop()
    for path in [self.path, *(slot.path for slot in self.slots.values())]:
      remove_socket(path)
    self.server = await loop.create_unix_server(self.accept, self.path)
    self.starting = True
    try:
      for slot in self.slots.values():
        await self.launch(slot)
      async with asyncio.timeout(self.start_timeout):
        while not all(slot.ready for slot in self.slots.values()):
          self.changed.clear()
          await self.changed.wait()
          if self.failed_start is not None:
            raise RuntimeError(self.failed_start)
    except TimeoutError:
      await self.close()
      waiting = [slot.index for slot in self.slots.values() if not slot.ready]
      raise RuntimeError(
        f'workers {waiting} not ready within {self.start_timeout}s'
      ) from None
    except BaseException:
      await self.close()
      raise
    finally:
      self.starting = False

  async def close(self):
    """Ask every worker to exit, then wait for them, killing those that don't."""
    self.closing = True
    self.broadcast('exit')
    processes = [
      slot.process
      for slot in self.slots.values()
      if slot.process is not None and slot.process.returncode is None
    ]
    if processes:
      waits = [asyncio.ensure_future(p.wait()) for p in processes]
      _, pending = await asyncio.wait(waits, timeout=EXIT_TIMEOUT)
      if pending:
        for process in processes:
          if process.returncode is None:
            logger.error('worker pid %d did not exit: killing it', process.pid)
            with contextlib.suppress(ProcessLookupError):
              process.kill()
        await asyncio.wait(pending, timeout=EXIT_TIMEOUT)
    for slot in self.slots.values():
      if slot.monitor is not None:
        slot.monitor.cancel()
      if slot.link is not None:
        slot.link.close()
    if self.server is not None:
      self.server.close()
      self.server = None
    for path in [self.path, *(slot.path for slot in self.slots.values())]:
      remove_socket(path)

  async def launch(self, slot: Slot, /):
    """Start a new incarnation of a worker."""
    slot.incarnation += 1
    slot.ready = False
    command = self.command(slot.index, slot.incarnation)
    slot.process = process = await asyncio.create_subprocess_exec(
      *command, **own_process_group()
    )
    logger.info(
      'worker %d started (pid %d, incarnation %d)',
      slot.index,
      process.pid,
      slot.incarnation,
    )
    slot.monitor = asyncio.create_task(
      self.watch(slot, process), name=f'pool:worker-{slot.index}', context=Context()
    )

  async def watch(self, slot: Slot, process: asyncio.subprocess.Process, /):
    """Wait for a worker process to exit; unless closing, its tasks are lost and it's relaunched."""
    code = await process.wait()
    if self.closing or slot.process is not process:
      return
    if self.starting:
      self.failed_start = f'worker {slot.index} exited with code {code} while starting'
      self.changed.set()
      return
    logger.critical('worker %d exited with code %s', slot.index, code)
    slot.ready = False
    if slot.link is not None:
      self.links.pop(slot.link, None)
      slot.link.close()
      slot.link = None
    self.handler.lost(slot, f'worker {slot.index} exited with code {code}')
    delay = RELAUNCH_DELAYS[min(slot.exits, len(RELAUNCH_DELAYS) - 1)]
    slot.exits += 1
    await asyncio.sleep(delay)
    if not self.closing:
      await self.launch(slot)

  def accept(self) -> Connection:
    """A connection from a worker; it says which with `hello`."""
    connection = Connection('worker ?', self.received, self.serve)
    connection.on_close.append(self.disconnected)
    return connection

  def disconnected(self, connection: Connection, /):
    """A worker's connection was lost: the worker is killed if it still runs."""
    slot = self.links.pop(connection, None)
    if slot is None or slot.link is not connection or self.closing:
      return
    slot.link = None
    slot.ready = False
    if slot.process is not None and slot.process.returncode is None:
      logger.critical('lost worker %d: killing it', slot.index)
      with contextlib.suppress(ProcessLookupError):
        slot.process.kill()

  def received(self, connection: Connection, message: tuple[Any, ...], /):
    """A message from a worker: `ready`, or one for the coordinator."""
    if (slot := self.links.get(connection)) is None:
      return
    if message[0] == 'ready':
      slot.ready = True
      slot.exits = 0
      logger.info('worker %d ready', slot.index)
      self.changed.set()
    else:
      self.handler.received(slot, message)

  async def serve(
    self, connection: Connection, op: str, args: tuple[Any, ...], /
  ) -> Any:
    """A request from a worker: `hello`, or one for the coordinator."""
    if op == 'hello':
      return self.hello(connection, *args)
    if (slot := self.links.get(connection)) is None:
      raise ControlError('say hello first')
    return await self.handler.serve(slot, op, args)

  def hello(
    self, connection: Connection, index: int, incarnation: int, pid: int, version: str
  ) -> dict[str, Any]:
    """Accept a worker's connection: what it needs to start serving."""
    slot = self.slots.get(index)
    if slot is None or slot.incarnation != incarnation:
      raise ControlError(f'unexpected worker {index} (incarnation {incarnation})')
    if version != ENGINE_VERSION:
      raise ControlError(
        f'worker {index} runs engine {version}, the coordinator {ENGINE_VERSION}'
      )
    if slot.link is not None:
      raise ControlError(f'worker {index} is already connected')
    connection.name = f'worker {index}'
    slot.link = connection
    self.links[connection] = slot
    logger.info('worker %d connected (pid %d)', index, pid)
    return {
      'paths': {i: s.path for i, s in self.slots.items()},
      **self.handler.welcome(slot),
    }


def worker_path(path: str, index: int, /) -> str:
  """Worker `index`'s socket, next to the coordinator's at `path`."""
  return f'{path}.w{index}'


def remove_socket(path: str, /):
  """Remove a stale Unix socket file, if any."""
  with contextlib.suppress(FileNotFoundError):
    if Path(path).is_socket():
      os.unlink(path)
