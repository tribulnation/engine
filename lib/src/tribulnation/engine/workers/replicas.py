"""Requirements on tasks of other workers: replicas, and RPCs and Streams through them (docs: internals/workers.md#replicas).

A task's requirement on a task another worker runs binds, as any other, to a
task in this worker's runtime: a *replica*, whose status, attempts and States
are copies kept by the worker that runs it (`serving`). So `when`, `get`,
`watch` and dependency loss work as for a local target, against values that
arrive in order, with every update and none conflated. RPCs
and Stream subscriptions on a replica go to that worker.

A worker opens one connection to each worker whose tasks it follows. Messages
on it, from the follower:

1. `('hello', index)`: which worker is connecting.
2. `('watch', key, token)`, `('unwatch', key)`: follow a task key, or stop.
3. `('call', id, key, attempt, method, args, kwargs)`, `('cancel', id)`: an RPC on
   an attempt, and its cancellation.
4. `('subscribe', id, key, attempt, stream)`, `('unsubscribe', id)`: a Stream
   subscription, and its end.

And from the worker that runs the task:

1. `('snapshot', key, token, state)`: the answer to a `watch`: the task's
   `(status, attempt, cells)`, with `cells` `None` before its first attempt, or
   `None` while nothing runs on the key there.
2. `('status', key, status, attempt)`: its status changed; attempt `0` is a
   new task on the key, before its first attempt.
3. `('attempt', key, attempt, cells)`: a new attempt, with every State and
   Derived value as `{name: (value, updated_at, monotonic)}`.
4. `('cell', key, attempt, name, value, updated_at, monotonic, sent)`: an
   update, sent at monotonic time `sent`.
5. `('lost', key, reason)`: the key can't be followed any more, e.g. a value
   didn't pickle; its dependents lose it.

A replica applies nothing about its key until the snapshot answering its own
`watch` (by `token`): messages a previous watch of the key was still getting
may arrive after it was dropped and followed again. Only `lost` applies at any
time: it fails closed.
6. `('result', id, ok, value)`: an RPC's result, or with `ok` false its error.
7. `('event', id, event)`, `('end', id, error)`: a Stream event, and the end
   of the subscription (`None` for a clean end).

`monotonic` is the update's `time.monotonic()`, which on one host is the same
clock in every process: a replica's age is the original's, so `max_age` and
`Stale` mean what they mean locally. For a Derived value it's its oldest
dependency's update.
"""

from typing_extensions import TYPE_CHECKING, Any, Callable, Mapping
from contextvars import Context
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from itertools import count
import asyncio
import logging
import time

from tribulnation.engine.diagnostics import latency
from tribulnation.engine.process import Status, TaskInfo, Unavailable
from tribulnation.engine.metrics.builtin import WORKER_REPLICA, WORKER_RPC
from tribulnation.engine.runtime import Attempt, Key, Task
from tribulnation.engine.runtime.cells import Cell
from tribulnation.engine.runtime.streams import LocalInbox
from tribulnation.engine.runtime.task import key_str

from .protocol import Connection, connect
from .remote import RemoteAttempt, RemotePublisher, close_publishers

if TYPE_CHECKING:
  from tribulnation.engine.runtime import Runtime

logger = logging.getLogger(__name__)

rpc_metric = WORKER_RPC.of().bind()
replica_metric = WORKER_REPLICA.of().bind()
rpc_latency = latency('worker.rpc')
"""Round trips of RPCs to other workers, as callers see them."""
replica_latency = latency('worker.replica')
"""Delay from a State or Derived update on another worker to its replica here."""

Snapshot = dict[str, tuple[Any, datetime, float]]
"""Every State and Derived value of an attempt: value, `updated_at`, monotonic time."""


@dataclass(eq=False)
class Replica:
  """A task key this worker follows on another worker."""

  task: Task
  """The replica task in this worker's runtime."""
  worker: int
  connection: Connection
  token: int
  """Identifies this watch of the key, for the snapshot that answers it."""
  synced: bool = False
  """The snapshot arrived: later messages about the key are this watch's."""


Locate = Callable[[Key], 'tuple[int, TaskInfo] | None']
"""The worker an active task key runs on, and its snapshot; `None` if none runs it."""


@dataclass(eq=False)
class Replicas:
  """The tasks of other workers this worker's tasks require, followed as replicas.

  Args:
    runtime: This worker's runtime.
    index: This worker.
    paths: Every worker's socket, by index.
    locate: Where an active task key runs.
  """

  runtime: 'Runtime'
  index: int
  paths: Mapping[int, str]
  locate: Locate
  replicas: dict[Key, Replica] = field(default_factory=dict)
  connections: dict[int, Connection] = field(default_factory=dict)
  """Connections to the workers whose tasks we follow, by index."""
  calls: dict[int, tuple[Connection, asyncio.Future[Any]]] = field(default_factory=dict)
  """Our RPCs in flight on other workers, by id."""
  inboxes: dict[int, tuple[Connection, LocalInbox[Any]]] = field(default_factory=dict)
  """Our Stream subscriptions on other workers, by id."""
  ids: 'count[int]' = field(default_factory=count)
  dials: 'set[asyncio.Task[None]]' = field(default_factory=set)
  """Connections being opened; referenced so they aren't garbage collected."""

  def close(self):
    """Close every connection to the other workers."""
    for connection in list(self.connections.values()):
      connection.close()

  def sync(self):
    """Follow exactly the keys our tasks require that other workers run.

    Called whenever our tasks or the directory change. A replica on a worker
    the key no longer runs on is ended, which its dependents see as loss. A
    task of ours that finished doesn't keep its key from being followed: the
    replica replaces its record (`owns`).
    """
    runtime = self.runtime
    wanted: dict[Key, tuple[int, TaskInfo] | None] = {}
    for task in list(runtime.tasks.values()):
      if task.replica or not task.active:
        continue
      for _, key, _ in task.targets.values():
        if not self.owns(key):
          wanted[key] = self.locate(key)
    for key, replica in list(self.replicas.items()):
      where = wanted.get(key)
      if where is None or where[0] != replica.worker:
        self.drop(key)
    for key, where in wanted.items():
      if where is not None and where[0] != self.index and key not in self.replicas:
        self.follow(key, *where)

  def owns(self, key: Key, /) -> bool:
    """Whether a task of ours has `key`: unfinished, or finished but blocking its key.

    A finished task's record otherwise stays only as history: the coordinator
    may start the key again on another worker, and our tasks that require it
    must then follow it there.
    """
    task = self.runtime.tasks.get(key)
    return (
      task is not None
      and not task.replica
      and (task.active or task.blocked is not None)
    )

  def follow(self, key: Key, worker: int, info: TaskInfo, /):
    """Add a replica of `key`, watched on `worker`."""
    process = self.runtime.processes.get(key.process)
    if process is None:
      logger.error('cannot follow %s: process not loaded here', key_str(key))
      return
    task = Task(process, key.id, info.params, {}, False)
    task.replica, task.worker = True, worker
    connection = self.connection(worker)
    token = next(self.ids)
    self.replicas[key] = Replica(task, worker, connection, token)
    self.runtime.tasks[key] = task
    self.runtime.graph.changed(key)
    connection.send('watch', key, token)

  def drop(self, key: Key, /, *, status: Status = 'stopped'):
    """Stop following `key`: end its replica, and forget it."""
    replica = self.replicas.pop(key)
    self.end(replica.task, status)
    if self.runtime.tasks.get(key) is replica.task:
      del self.runtime.tasks[key]
      self.runtime.graph.changed(key)
    replica.connection.send('unwatch', key)

  def release(self, key: Key, /):
    """A task of ours starts on `key`: a replica of it must end first."""
    if key in self.replicas:
      self.drop(key)

  def end(self, task: Task, status: Status, /):
    """Move a replica to a status it doesn't run in, ending its attempt."""
    runtime = self.runtime
    attempt = task.attempt
    was_running = task.status == 'running'
    runtime.set_status(task, status)
    if was_running and attempt is not None:
      runtime.graph.ended(attempt)
      close_publishers(attempt, f'{attempt.label} ended')

  def connection(self, worker: int, /) -> Connection:
    """The connection to `worker`, opened on first use."""
    if (connection := self.connections.get(worker)) is not None:
      return connection
    connection = Connection(f'worker {worker}', self.received)
    connection.on_close.append(partial(self.disconnected, worker))
    self.connections[worker] = connection
    connection.send('hello', self.index)

    async def dial():
      try:
        await connect(self.paths[worker], connection)
      except OSError as exc:
        logger.error('cannot connect to worker %d: %s', worker, exc)

    task = asyncio.create_task(dial(), name=f'worker:dial-{worker}', context=Context())
    self.dials.add(task)
    task.add_done_callback(self.dials.discard)
    return connection

  def disconnected(self, worker: int, connection: Connection, /):
    """A connection to another worker was lost: what we followed there is lost."""
    if self.connections.get(worker) is connection:
      del self.connections[worker]
    for key, replica in list(self.replicas.items()):
      if replica.connection is connection:
        self.drop(key, status='error')
    error = Unavailable(f'worker {worker} is gone')
    for id, (via, inbox) in list(self.inboxes.items()):
      if via is connection:
        del self.inboxes[id]
        inbox.fail(error)
    for via, future in self.calls.values():
      if via is connection and not future.done():
        future.set_exception(error)

  def received(self, connection: Connection, message: tuple[Any, ...], /):
    """A message from a worker we follow tasks on."""
    kind = message[0]
    if kind == 'cell':
      _, key, number, name, value, updated_at, mono, sent = message
      delay = time.monotonic() - sent
      replica_latency.record(delay)
      replica_metric.observe(delay)
      replica = self.synced(key)
      attempt = None if replica is None else replica.task.attempt
      if attempt is not None and attempt.number == number:
        cell = attempt.cells[name]
        cell.value, cell.updated_at, cell.updated_mono = value, updated_at, mono
        cell.notify()
    elif kind == 'result':
      _, id, ok, value = message
      entry = self.calls.get(id)
      if entry is not None and not entry[1].done():
        if ok:
          entry[1].set_result(value)
        else:
          entry[1].set_exception(value)
    elif kind == 'event':
      _, id, event = message
      if (entry := self.inboxes.get(id)) is not None and not entry[1].push(event):
        self.unsubscribe(connection, id)
    elif kind == 'end':
      _, id, error = message
      if (entry := self.inboxes.pop(id, None)) is not None:
        if error is None:
          entry[1].close()
        else:
          entry[1].fail(error)
    elif kind == 'status':
      _, key, status, number = message
      if (replica := self.synced(key)) is not None:
        self.restatus(replica, status, number)
    elif kind == 'attempt':
      _, key, number, cells = message
      if (replica := self.synced(key)) is not None:
        self.reattempt(replica, number, cells)
    elif kind == 'snapshot':
      _, key, token, state = message
      replica = self.replicas.get(key)
      if replica is not None and replica.token == token:
        replica.synced = True
        if state is not None:
          status, number, cells = state
          if cells is not None:
            self.reattempt(replica, number, cells)
          self.restatus(replica, status, number)
    elif kind == 'lost':
      _, key, reason = message
      logger.error('lost %s: %s', key_str(key), reason)
      if key in self.replicas:
        self.drop(key, status='error')

  def synced(self, key: Key, /) -> Replica | None:
    """The replica of `key`, once the snapshot answering its watch arrived."""
    if (replica := self.replicas.get(key)) is not None and replica.synced:
      return replica

  def restatus(self, replica: Replica, status: Status, number: int, /):
    """Apply a status of the followed task; attempt 0 is a new task on the key."""
    task = replica.task
    if number == 0 and task.attempt is not None:
      self.end(task, 'stopped')
      task.attempt = None
    elif number != (0 if task.attempt is None else task.attempt.number):
      return
    if status == 'running' or task.status != 'running':
      self.runtime.set_status(task, status)
    else:
      self.end(task, status)

  def reattempt(self, replica: Replica, number: int, cells: Snapshot, /):
    """A new attempt of the followed task, with its values."""
    task = replica.task
    if task.attempt is not None and task.status == 'running':
      self.end(task, 'stopping')
    attempt = Attempt(task, number)
    remote = RemoteAttempt(self, replica.connection, task.key, number)
    attempt.remote = remote
    for name, (value, updated_at, mono) in cells.items():
      cell = Cell[Any](value, updated_at, mono)
      cell.listeners.append(partial(self.runtime.updated, attempt, name))
      attempt.cells[name] = cell
    attempt.publishers = {
      name: RemotePublisher(replicas=self, remote=remote, stream=name)
      for name in task.process.members.streams
    }
    task.attempt = attempt
    task.attempts = number
    self.runtime.graph.changed(task.key)
    self.runtime.events.notify()

  async def call(
    self,
    remote: RemoteAttempt,
    method: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    /,
  ) -> Any:
    """Run an RPC on another worker's attempt; cancelling cancels it there.

    Raises:
      Unavailable: if the connection to that worker is or gets lost.
      Exception: whatever pickling the arguments raised, or the RPC raised.
    """
    id = next(self.ids)
    connection = remote.connection
    started = time.perf_counter()
    if not connection.send('call', id, remote.key, remote.number, method, args, kwargs):
      raise Unavailable(f'{key_str(remote.key)}: {connection.name} is gone')
    future = asyncio.get_running_loop().create_future()
    self.calls[id] = (connection, future)
    try:
      return await future
    except asyncio.CancelledError:
      if future.cancelled():
        connection.send('cancel', id)
      raise
    finally:
      del self.calls[id]
      elapsed = time.perf_counter() - started
      rpc_latency.record(elapsed)
      rpc_metric.observe(elapsed)

  def subscribe(
    self, remote: RemoteAttempt, stream: str, inbox: LocalInbox[Any], /
  ) -> int:
    """Open a Stream subscription on another worker's attempt, feeding `inbox`."""
    id = next(self.ids)
    self.inboxes[id] = (remote.connection, inbox)
    if not remote.connection.send('subscribe', id, remote.key, remote.number, stream):
      del self.inboxes[id]
      inbox.fail(
        Unavailable(f'{key_str(remote.key)}: {remote.connection.name} is gone')
      )
    return id

  def unsubscribe(self, connection: Connection, id: int, /):
    """End one of our Stream subscriptions on another worker."""
    if self.inboxes.pop(id, None) is not None:
      connection.send('unsubscribe', id)
