"""Serving this worker's tasks to the workers that follow them: replication, RPCs, Streams (docs: internals/workers.md#replicas).

The other end of `replicas`, whose docstring lists the messages. Each worker
listens on its own Unix socket. A follower watching a key gets a snapshot,
then every status change, attempt and State or Derived update of the task on
that key, in order; this worker runs the RPCs it sends, attributed to the
attempt they name, and forwards the Stream events it subscribes to.
"""

from typing_extensions import TYPE_CHECKING, Any, Callable, Iterable
from contextvars import Context
from dataclasses import dataclass, field
from functools import partial
import asyncio
import logging
import time

from tribulnation.engine.process import TaskInfo, Unavailable
from tribulnation.engine.process.stream import Overflow
from tribulnation.engine.runtime import Attempt, Key, enter_attempt
from tribulnation.engine.runtime.streams import LocalPublisher
from tribulnation.engine.runtime.task import key_str

from .protocol import Connection, encode, portable
from .replicas import Snapshot

if TYPE_CHECKING:
  from tribulnation.engine.runtime import Runtime

logger = logging.getLogger(__name__)

STREAM_BACKLOG = 64 << 20
"""Bytes a connection may hold unsent before a Stream subscription over it fails
as overflowing: the other worker's bounded inbox can't bound what waits here."""


def snapshot(attempt: Attempt, /) -> Snapshot:
  """The values of every cell of `attempt`, with their update times."""
  now = time.monotonic()
  return {
    name: (cell.value, cell.updated_at, now - cell.age())
    for name, cell in attempt.cells.items()
  }


@dataclass(eq=False)
class Forwarder:
  """One Stream subscription from another worker, as an inbox of the publisher."""

  connection: Connection
  id: int
  publisher: LocalPublisher[Any]
  forget: Callable[[], object]
  """Drops it from `Serving.forwarders`: the subscriber won't `unsubscribe` after `end`."""

  def push(self, item: Any, /) -> bool:
    """Send an event; fail the subscription if it can't, or the connection is backed up."""
    if self.connection.backlog() > STREAM_BACKLOG:
      self.fail(Overflow(f'more than {STREAM_BACKLOG} bytes unsent to the subscriber'))
      return False
    try:
      return self.connection.send('event', self.id, item)
    except Exception as exc:
      logger.error('stream event of %s did not pickle: %r', self.publisher, exc)
      self.fail(portable(exc))
      return False

  def fail(self, exc: Exception, /):
    """End the subscription with `exc`."""
    self.forget()
    self.connection.send('end', self.id, portable(exc))


@dataclass(eq=False)
class Serving:
  """This worker's tasks, served to the workers following them.

  Args:
    runtime: This worker's runtime.
    path: This worker's Unix socket.
  """

  runtime: 'Runtime'
  path: str
  followers: dict[Key, set[Connection]] = field(default_factory=dict)
  """Workers following each of our task keys."""
  served: dict[tuple[Connection, int], asyncio.Task[Any]] = field(default_factory=dict)
  """RPCs other workers run here, by connection and id."""
  forwarders: dict[tuple[Connection, int], Forwarder] = field(default_factory=dict)
  """Stream subscriptions of other workers here, by connection and id."""
  accepted: set[Connection] = field(default_factory=set)
  """Connections from the workers following our tasks."""
  server: asyncio.Server | None = None

  async def __aenter__(self):
    events = self.runtime.events
    events.change_handlers.append(self.changed)
    events.attempt_handlers.append(self.attempted)
    events.update_handlers.append(self.updated)
    loop = asyncio.get_running_loop()
    self.server = await loop.create_unix_server(self.accept, self.path)
    return self

  async def __aexit__(self, *exc: object):
    events = self.runtime.events
    events.change_handlers.remove(self.changed)
    events.attempt_handlers.remove(self.attempted)
    events.update_handlers.remove(self.updated)
    if self.server is not None:
      self.server.close()
    for connection in list(self.accepted):
      connection.close()

  def accept(self) -> Connection:
    """A connection from a worker that follows our tasks."""
    connection = Connection('worker ?', self.serve)
    connection.on_close.append(self.left)
    self.accepted.add(connection)
    return connection

  def left(self, connection: Connection, /):
    """A follower went away: stop sending to it, cancel its calls and subscriptions."""
    self.accepted.discard(connection)
    for key, followers in list(self.followers.items()):
      followers.discard(connection)
      if not followers:
        del self.followers[key]
    for (via, id), job in list(self.served.items()):
      if via is connection:
        job.cancel()
    for (via, id), forwarder in list(self.forwarders.items()):
      if via is connection:
        del self.forwarders[(via, id)]
        forwarder.publisher.unsubscribe(forwarder)

  def serve(self, connection: Connection, message: tuple[Any, ...], /):
    """A message from a worker that follows our tasks."""
    kind = message[0]
    if kind == 'call':
      _, id, key, number, method, args, kwargs = message
      self.run_call(connection, id, key, number, method, args, kwargs)
    elif kind == 'cancel':
      _, id = message
      if (job := self.served.pop((connection, id), None)) is not None:
        job.cancel()
    elif kind == 'watch':
      _, key, token = message
      self.followers.setdefault(key, set()).add(connection)
      self.describe(connection, key, token)
    elif kind == 'unwatch':
      _, key = message
      if (followers := self.followers.get(key)) is not None:
        followers.discard(connection)
        if not followers:
          del self.followers[key]
    elif kind == 'subscribe':
      _, id, key, number, stream = message
      self.open_stream(connection, id, key, number, stream)
    elif kind == 'unsubscribe':
      _, id = message
      if (forwarder := self.forwarders.pop((connection, id), None)) is not None:
        forwarder.publisher.unsubscribe(forwarder)
    elif kind == 'hello':
      _, index = message
      connection.name = f'worker {index}'

  def running(self, key: Key, number: int, /) -> Attempt | None:
    """Our attempt `number` of `key`, if it's the current one and running."""
    task = self.runtime.tasks.get(key)
    if (
      task is not None
      and not task.replica
      and task.status == 'running'
      and (attempt := task.attempt) is not None
      and attempt.number == number
    ):
      return attempt

  def run_call(
    self,
    connection: Connection,
    id: int,
    key: Key,
    number: int,
    method: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
  ):
    """Run an RPC another worker made, attributed to our attempt, and send its result."""
    if (attempt := self.running(key, number)) is None:
      error = Unavailable(f'{key_str(key)}#{number} is not running')
      connection.send('result', id, False, error)
      return
    rpc = attempt.task.process.members.rpcs.get(method)
    if rpc is None:
      error = AttributeError(f'{key_str(key)} has no RPC {method!r}')
      connection.send('result', id, False, error)
      return
    context = Context()
    context.run(enter_attempt, attempt)
    # Started eagerly: an RPC that doesn't wait, like most, answers at once.
    job = asyncio.Task(
      rpc.invoke(attempt.instance, *args, **kwargs),
      loop=asyncio.get_running_loop(),
      name=f'{attempt.label}.{method}',
      context=context,
      eager_start=True,
    )
    if job.done():
      self.answered(connection, id, job)
    else:
      self.served[(connection, id)] = job
      job.add_done_callback(partial(self.answered, connection, id))

  def answered(self, connection: Connection, id: int, job: asyncio.Task[Any], /):
    """Send a finished RPC's result, unless the caller cancelled it."""
    self.served.pop((connection, id), None)
    if job.cancelled():
      return
    if (error := job.exception()) is not None:
      connection.send('result', id, False, portable(error))
      return
    try:
      connection.send('result', id, True, job.result())
    except Exception as exc:
      connection.send('result', id, False, portable(exc))

  def open_stream(
    self, connection: Connection, id: int, key: Key, number: int, stream: str
  ):
    """Attach another worker's Stream subscription to our attempt's publisher."""
    if (attempt := self.running(key, number)) is None:
      error = Unavailable(f'{key_str(key)}#{number} is not running')
      connection.send('end', id, error)
      return
    publisher = attempt.publishers[stream]
    forget = partial(self.forwarders.pop, (connection, id), None)
    forwarder = Forwarder(connection, id, publisher, forget)
    publisher.attach(forwarder)
    self.forwarders[(connection, id)] = forwarder

  def describe(self, connection: Connection, key: Key, token: int, /):
    """Answer a watch with everything about `key`: its status, attempt and values."""
    task = self.runtime.tasks.get(key)
    if task is None or task.replica:
      connection.send('snapshot', key, token, None)
    elif (attempt := task.attempt) is None:
      connection.send('snapshot', key, token, (task.status, 0, None))
    else:
      state = (task.status, attempt.number, snapshot(attempt))
      self.send([connection], key, 'snapshot', key, token, state)

  def send(self, followers: Iterable[Connection], key: Key, /, *message: Any) -> bool:
    """Send followers a message about `key`, encoded once; if it doesn't pickle, they lose `key`."""
    try:
      frame = encode(message)
    except Exception as exc:
      for connection in list(followers):
        logger.error(
          '%s can no longer be followed by %s: %r', key_str(key), connection.name, exc
        )
        connection.send('lost', key, f'{type(exc).__name__}: {exc}')
        self.followers.get(key, set()).discard(connection)
      return False
    for connection in list(followers):
      connection.write(frame)
    return True

  def changed(self, info: TaskInfo, /):
    """Change handler: tell followers of the task's new status."""
    if not self.followers:
      return
    key = Key(info.process, info.id)
    for connection in list(self.followers.get(key, ())):
      connection.send('status', key, info.status, info.attempt)

  def attempted(self, attempt: Attempt, /):
    """Attempt handler: send followers the new attempt's values."""
    if not self.followers or not (followers := self.followers.get(attempt.task.key)):
      return
    key = attempt.task.key
    self.send(followers, key, 'attempt', key, attempt.number, snapshot(attempt))

  def updated(self, attempt: Attempt, name: str, /):
    """Update handler: send followers the new value."""
    if not self.followers or not (followers := self.followers.get(attempt.task.key)):
      return
    cell = attempt.cells[name]
    now = time.monotonic()
    key = attempt.task.key
    self.send(
      followers,
      key,
      'cell',
      key,
      attempt.number,
      name,
      cell.value,
      cell.updated_at,
      now - cell.age(),
      now,
    )
