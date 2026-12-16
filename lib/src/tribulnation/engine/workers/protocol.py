"""Framed messages over Unix sockets: coordinator ↔ worker and worker ↔ worker (docs: internals/workers.md#the-wire).

Every message is a tuple whose first item names it, pickled (protocol 5) and
framed with its 4-byte big-endian length. Tuples rather than classes, because
they pickle about five times faster, and replication and RPCs between workers
are on hot paths. Each module that speaks the protocol documents its messages.
Both ends run the same deployment, so their pickles agree: the coordinator
refuses a worker of another engine version (`hello`).

A request is `('req', id, op, *args)`, answered with `('rep', id, ok, value)`:
the result, or with `ok` false the exception it raised. A connection serves a
request in a task of its own, started eagerly so that requests begin in the
order they arrived, relative to each other and to plain messages.

A message goes to the socket as soon as it's sent, without waiting for the
next event-loop iteration: RPCs and State replication are latency-sensitive.
Messages sent while connecting are queued until connected. A message that
can't be decoded closes the connection: a peer that may have missed one can't
be trusted to agree on the rest.
"""

from typing_extensions import Any, Awaitable, Callable
from contextvars import Context
from dataclasses import dataclass, field
from itertools import count
import asyncio
import logging
import pickle
import struct

logger = logging.getLogger(__name__)

HEADER = struct.Struct('>I')
"""Frame header: the length of the pickled message."""
MAX_FRAME = 1 << 30
"""Largest frame accepted, in bytes; a longer one means a corrupt stream."""

Message = tuple[Any, ...]
Receive = Callable[['Connection', Message], None]
"""Handles a plain message (not a request or a reply), synchronously."""
Serve = Callable[['Connection', str, tuple[Any, ...]], Awaitable[Any]]
"""Serves a request: its op and args; returns the reply or raises."""


class ConnectionLost(ConnectionError):
  """The other end of a connection went away; pending requests fail with it."""


def encode(message: Message, /) -> bytes:
  """A framed message.

  Raises:
    pickle.PicklingError, TypeError, AttributeError: if something in it can't be pickled.
  """
  payload = pickle.dumps(message, protocol=5)
  return HEADER.pack(len(payload)) + payload


def portable(exc: BaseException, /) -> Exception:
  """`exc`, or a `RuntimeError` describing it if it can't cross a connection."""
  try:
    if isinstance(exc, Exception):
      pickle.loads(pickle.dumps(exc, protocol=5))
      return exc
  except Exception:
    pass
  return RuntimeError(f'{type(exc).__name__}: {exc}')


@dataclass(eq=False)
class Connection(asyncio.Protocol):
  """One end of an ordered, framed connection.

  Args:
    name: For logs, e.g. `worker 2`.
    receive: Handles plain messages.
    serve: Serves requests; without it, requests are refused.
  """

  name: str
  receive: Receive
  serve: Serve | None = None
  transport: asyncio.Transport | None = field(default=None, init=False)
  closed: asyncio.Future[None] = field(init=False)
  """Resolved once the connection is lost, or failed to connect."""
  on_close: list[Callable[['Connection'], None]] = field(default_factory=list)
  """Called once the connection is lost, after pending requests failed."""
  buffer: list[bytes] = field(default_factory=list, init=False)
  """Frames sent before the connection was made, not yet written."""
  inbox: bytearray = field(default_factory=bytearray, init=False)
  """Received bytes not yet decoded."""
  pending: dict[int, asyncio.Future[Any]] = field(default_factory=dict, init=False)
  """Requests sent and not yet answered, by id."""
  serving: set[asyncio.Task[None]] = field(default_factory=set, init=False)
  ids: 'count[int]' = field(default_factory=count, init=False)

  def __post_init__(self):
    self.closed = asyncio.get_running_loop().create_future()

  # asyncio.Protocol

  def connection_made(self, transport: asyncio.BaseTransport):
    self.transport = transport  # type: ignore[assignment]
    self.flush()

  def data_received(self, data: bytes):
    inbox = self.inbox
    inbox += data
    start, end = 0, len(inbox)
    try:
      while end - start >= HEADER.size:
        (size,) = HEADER.unpack_from(inbox, start)
        if size > MAX_FRAME:
          raise ValueError(f'frame of {size} bytes')
        if end - start - HEADER.size < size:
          break
        start += HEADER.size
        message = pickle.loads(inbox[start : start + size])
        start += size
        self.dispatch(message)
    except Exception:
      logger.exception('%s: undecodable message; closing the connection', self.name)
      self.close()
    finally:
      del inbox[:start]

  def connection_lost(self, exc: Exception | None):
    if self.closed.done():
      return
    self.closed.set_result(None)
    self.transport = None
    error = ConnectionLost(f'{self.name}: connection lost')
    for future in self.pending.values():
      if not future.done():
        future.set_exception(error)
    self.pending.clear()
    for task in self.serving:
      task.cancel()
    for callback in list(self.on_close):
      try:
        callback(self)
      except Exception:
        logger.exception('%s: close callback failed', self.name)

  # Sending

  @property
  def open(self) -> bool:
    """Whether messages can still be sent: connected or connecting, and not closing."""
    if self.closed.done():
      return False
    return self.transport is None or not self.transport.is_closing()

  def send(self, *message: Any) -> bool:
    """Write a message, or queue it until connected.

    Returns:
      `False` if the connection is closed, and the message was dropped.

    Raises:
      pickle.PicklingError, TypeError, AttributeError: if the message can't be pickled.
    """
    if not self.open:
      return False
    return self.write(encode(message))

  def write(self, frame: bytes, /) -> bool:
    """Write a frame from `encode`, e.g. one message encoded once for several connections.

    Returns:
      `False` if the connection is closed, and the frame was dropped.
    """
    if not self.open:
      return False
    if self.transport is None:
      self.buffer.append(frame)
    else:
      self.transport.write(frame)
    return True

  def flush(self):
    """Write the frames queued while connecting."""
    if self.transport is None or not self.buffer:
      return
    frames, self.buffer = self.buffer, []
    if not self.transport.is_closing():
      self.transport.write(b''.join(frames))

  def backlog(self) -> int:
    """Bytes sent but not yet handed to the socket."""
    written = 0 if self.transport is None else self.transport.get_write_buffer_size()
    return written + sum(len(frame) for frame in self.buffer)

  async def request(self, op: str, *args: Any) -> Any:
    """Send a request and wait for its reply.

    Raises:
      ConnectionLost: if the connection is or gets lost first.
      Exception: whatever serving it raised on the other end.
    """
    id = next(self.ids)
    future = asyncio.get_running_loop().create_future()
    self.pending[id] = future
    try:
      if not self.send('req', id, op, *args):
        raise ConnectionLost(f'{self.name}: connection lost')
      return await future
    finally:
      self.pending.pop(id, None)

  def close(self):
    """Close the connection after the queued frames; `connection_lost` follows."""
    if self.transport is not None:
      self.flush()
      self.transport.close()
    else:
      self.connection_lost(None)

  # Receiving

  def dispatch(self, message: Message):
    """Route a decoded message: a reply, a request, or a plain message."""
    kind = message[0]
    if kind == 'rep':
      _, id, ok, value = message
      future = self.pending.get(id)
      if future is not None and not future.done():
        if ok:
          future.set_result(value)
        else:
          future.set_exception(value)
    elif kind == 'req':
      _, id, op, *args = message
      task = asyncio.Task(
        self.answer(id, op, tuple(args)),
        loop=asyncio.get_running_loop(),
        name=f'{self.name}:{op}',
        context=Context(),
        eager_start=True,
      )
      if not task.done():
        self.serving.add(task)
        task.add_done_callback(self.serving.discard)
    else:
      try:
        self.receive(self, message)
      except Exception:
        logger.exception('%s: handling %r failed', self.name, kind)

  async def answer(self, id: int, op: str, args: tuple[Any, ...]):
    """Serve one request and send its reply."""
    try:
      if self.serve is None:
        raise RuntimeError(f'{self.name} serves no requests')
      value = await self.serve(self, op, args)
    except asyncio.CancelledError:
      if self.open:
        self.reply(id, False, ConnectionLost(f'{self.name}: request cancelled'))
      raise
    except Exception as exc:
      self.reply(id, False, exc)
    else:
      self.reply(id, True, value)

  def reply(self, id: int, ok: bool, value: Any):
    """Send a reply, or the error that pickling it raised."""
    try:
      self.send('rep', id, ok, value if ok else portable(value))
    except Exception as exc:
      self.send('rep', id, False, portable(exc))


async def connect(path: str, connection: Connection, /) -> Connection:
  """Connect `connection` to the Unix socket at `path`; it's lost if that fails.

  Raises:
    OSError: if nothing accepts connections at `path`.
  """
  try:
    await asyncio.get_running_loop().create_unix_connection(lambda: connection, path)
  except OSError as exc:
    connection.connection_lost(exc)
    raise
  return connection
