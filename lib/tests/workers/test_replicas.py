"""A worker's replicas, with its coordinator and the worker it follows scripted: message orders real workers only produce under load (docs: internals/workers.md#replicas)."""

from typing_extensions import Any, AsyncIterator, Callable, cast
from dataclasses import dataclass
import asyncio
import time

import pytest
import pytest_asyncio

from tribulnation.engine.process import BaseParams, Status, TaskInfo
from tribulnation.engine.runtime import Key
from tribulnation.engine.runtime.task import now
from tribulnation.engine.workers.protocol import Connection, encode
from tribulnation.engine.workers.replicas import Replicas, Snapshot
from tribulnation.engine.workers.worker import Worker, WorkerRuntime

from procs import Follower, Source

pytestmark = pytest.mark.asyncio

SHARED = Key(Source.name, 'shared')


@dataclass(eq=False)
class Scripted:
  """Worker 1, fed by the test what the coordinator and worker 0 send it."""

  worker: Worker
  runtime: WorkerRuntime
  replicas: Replicas
  peer: Connection
  """Worker 1's connection to worker 0, never connected: what it sends stays queued."""

  def place(self, status: Status, attempt: int, /):
    """The coordinator's broadcast of `source/shared`'s record, on worker 0."""
    info = TaskInfo[BaseParams](
      process=SHARED.process,
      id=SHARED.id,
      params=BaseParams(),
      status=status,
      attempt=attempt,
      stop_reason=None,
      error=None,
      traceback=None,
      started_at=None,
      stopped_at=None,
    )
    self.worker.link.data_received(encode(('directory', SHARED, info, 0)))

  def serve(self, *messages: tuple[Any, ...]):
    """Worker 0's messages about `source/shared`, read in one go."""
    self.peer.data_received(b''.join(encode(message) for message in messages))

  def snapshot(self, **values: Any) -> tuple[Any, ...]:
    """Worker 0's answer to worker 1's current watch: attempt 1 running, with `values`."""
    token = self.replicas.replicas[SHARED].token
    return ('snapshot', SHARED, token, ('running', 1, cells(**values)))

  def value(self, id: str, name: str) -> Any:
    """A State of worker 1's Follower task `id`; `None` before its first attempt."""
    attempt = self.runtime.tasks[Key(Follower.name, id)].attempt
    return None if attempt is None else attempt.cells[name].value


def cells(**values: Any) -> Snapshot:
  """An attempt's values, as a snapshot or an `attempt` message carries them."""
  return {name: (value, now(), time.monotonic()) for name, value in values.items()}


def cell(attempt: int, name: str, value: Any) -> tuple[Any, ...]:
  """An update of a value of `source/shared`'s attempt."""
  mono = time.monotonic()
  return ('cell', SHARED, attempt, name, value, now(), mono, mono)


@pytest_asyncio.fixture
async def scripted() -> AsyncIterator[Scripted]:
  """Worker 1, running no task yet."""
  worker = Worker(None, 1, 1, {})
  async with WorkerRuntime(
    cast(Any, None), waiting_timeout=1, link=worker.link
  ) as runtime:
    worker.runtime = runtime
    runtime.register(Follower)
    replicas = Replicas(runtime, 1, {0: 'unused'}, runtime.directory.locate)
    peer = replicas.connections[0] = Connection('worker 0', replicas.received)
    runtime.replicas = replicas
    yield Scripted(worker, runtime, replicas, peer)


async def until(condition: Callable[[], bool], timeout: float = 2):
  """Wait until a condition holds."""
  async with asyncio.timeout(timeout):
    while not condition():
      await asyncio.sleep(0.005)


async def test_optional_watch_follows_a_restart_seen_before_the_directory(
  scripted: Scripted,
):
  # The order of test_coordinator.py's
  # test_optional_requirement_follows_restarts_across_workers when it hung.
  scripted.place('running', 1)
  scripted.runtime.spawn(Follower, 'f', BaseParams(), explicit=True)
  scripted.serve(scripted.snapshot(ready=True, price=0.0))
  await until(lambda: scripted.value('f', 'prices') == [0.0])
  scripted.serve(cell(1, 'price', 3.0))
  await until(lambda: scripted.value('f', 'prices') == [0.0, 3.0])

  # Worker 1 reads that source/shared is stopping, then stalls while worker 0
  # restarts it: worker 0 streams the new task on the watch worker 1 hasn't
  # dropped yet, since it hasn't read the coordinator's broadcasts. Worker 1
  # reads the stream first: its replica takes the new task, which the follower
  # may use. Then the broadcasts: stopped drops the replica, starting follows
  # the key again. The follower resumes only after all of it.
  scripted.serve(('status', SHARED, 'stopping', 1))
  await asyncio.sleep(0.05)
  scripted.serve(
    ('status', SHARED, 'stopped', 1),
    ('status', SHARED, 'starting', 0),
    ('attempt', SHARED, 1, cells(ready=False, price=0.0)),
    ('status', SHARED, 'running', 1),
    cell(1, 'ready', True),
  )
  scripted.place('stopping', 1)
  scripted.place('stopped', 1)
  scripted.place('starting', 0)
  scripted.place('running', 1)
  await asyncio.sleep(0.05)

  # Unavailable until worker 0 answers the new watch: nothing to watch meanwhile.
  assert scripted.value('f', 'prices') == [0.0, 3.0]
  scripted.serve(scripted.snapshot(ready=True, price=0.0))
  await until(lambda: scripted.value('f', 'prices') == [0.0, 3.0, 0.0])
  scripted.serve(cell(1, 'price', 3.0))
  await until(lambda: scripted.value('f', 'prices') == [0.0, 3.0, 0.0, 3.0])
