"""Live `ui` Stream events, fanned out to filtered subscribers with bounded queues.

Unlike States, every event matters, so none is coalesced; a subscriber that
falls behind loses events (counted, reported once it catches up) rather than
slowing the feed or the other subscribers. Nothing is replayed.
"""

from collections.abc import AsyncIterator, Callable, Iterable
from typing_extensions import Any, Protocol
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
import asyncio
import json

from pydantic_core import to_jsonable_python

from tribulnation.engine.runtime import StreamUpdate

from .wire import DroppedEvent, Event, StreamEvent, state_value

QUEUE_SIZE = 1000
"""Events a subscriber may fall behind by before losing them."""

PING_INTERVAL = 25.0
"""Seconds of silence before a keep-alive, on SSE and on the websocket."""


class JsonSocket(Protocol):
  """Where `feed_socket` sends: a websocket."""

  async def send_json(self, data: Any, /) -> None:
    """Send one JSON message."""
    ...


@dataclass(frozen=True)
class Selector:
  """Which Streams to receive: shell-style patterns on process, id and Stream name."""

  process: str = '*'
  id: str = '*'
  name: str = '*'

  @classmethod
  def parse(cls, text: str) -> 'Selector':
    """`<process>[/<id>][:<name>]`, each part a pattern; a missing part, or `*` alone, matches all.

    The name follows the last `:`, so an id containing `:` needs an explicit
    name, e.g. `maker/acct:perp:BTC:*`.
    """
    key, colon, name = text.strip().rpartition(':')
    if not colon:
      key, name = name, '*'
    process, _, id = key.partition('/')
    return cls(process or '*', id or '*', name or '*')

  def matches(self, update: StreamUpdate, /) -> bool:
    """Whether `update` is one of the selected Streams."""
    return (
      fnmatchcase(update.process, self.process)
      and fnmatchcase(update.id, self.id)
      and fnmatchcase(update.name, self.name)
    )


def parse_selectors(text: str) -> list[Selector]:
  """Comma-separated selectors, e.g. `order-manager/*:events,maker/a`."""
  return [Selector.parse(part) for part in text.split(',') if part.strip()]


def task_selectors(tasks: Iterable[str], names: Iterable[str]) -> list[Selector]:
  """Selectors for every Stream `name` of every task `process/id`; empty means all."""
  keys = [task.partition('/') for task in tasks] or [('*', '/', '*')]
  streams = list(names) or ['*']
  return [
    Selector(process or '*', id or '*', name)
    for process, _, id in keys
    for name in streams
  ]


@dataclass(eq=False)
class Subscription:
  """One consumer's filter and queue of `(seq, event)`."""

  selectors: list[Selector]
  queue: 'asyncio.Queue[tuple[int, StreamEvent]]'
  dropped: int = 0
  """Events dropped since last reported, see `take_dropped`."""

  def matches(self, update: StreamUpdate, /) -> bool:
    """Whether any selector selects `update`."""
    return any(selector.matches(update) for selector in self.selectors)

  def offer(self, seq: int, event: StreamEvent, /):
    """Queue an event; a full queue drops it and counts it."""
    try:
      self.queue.put_nowait((seq, event))
    except asyncio.QueueFull:
      self.dropped += 1

  def take_dropped(self) -> int:
    """Events dropped since the last call, once the queue has drained; else `0`."""
    if self.queue.empty() and self.dropped:
      dropped, self.dropped = self.dropped, 0
      return dropped
    return 0


@dataclass(eq=False)
class StreamFeed:
  """Turn `ui` Stream events into `stream` events for each subscriber that selects them."""

  start: Callable[[str, str], int]
  """A task's current start, by process and id."""
  queue_size: int = QUEUE_SIZE
  subscribers: list[Subscription] = field(default_factory=list)
  seq: int = 0
  """Number of the last event delivered to anyone; SSE event ids."""

  def subscribe(self, selectors: list[Selector], /) -> Subscription:
    """A new subscription, receiving matching events from now on."""
    subscription = Subscription(selectors, asyncio.Queue(self.queue_size))
    self.subscribers.append(subscription)
    return subscription

  def unsubscribe(self, subscription: Subscription, /):
    """Stop delivering to `subscription`."""
    self.subscribers = [s for s in self.subscribers if s is not subscription]

  def published(self, update: StreamUpdate, /):
    """Stream handler: serialize once, and offer to every matching subscriber."""
    matching = [s for s in self.subscribers if s.matches(update)]
    if matching:
      self.seq += 1
      event = stream_event(update, start=self.start(update.process, update.id))
      for subscription in matching:
        subscription.offer(self.seq, event)


def stream_event(update: StreamUpdate, *, start: int) -> StreamEvent:
  """Wire event of a Stream event, in its task's `start`."""
  data, truncated = state_value(update.event)
  return StreamEvent(
    t='stream',
    key=f'{update.process}/{update.id}',
    start=start,
    attempt=update.attempt,
    name=update.name,
    data=data,
    ts=update.ts,
    truncated=truncated,
  )


async def sse_frames(
  feed: StreamFeed, selectors: list[Selector], *, ping: float = PING_INTERVAL
) -> AsyncIterator[str]:
  """Server-sent events of a new subscription, until the consumer stops iterating.

  Starts with a `: subscribed` comment once events are being collected; then
  `id: <seq>` and `data: <StreamEvent>` per event, `event: dropped` with
  `{"count": n}` once the queue drained after drops, and `: ping` after `ping`
  seconds of silence.
  """
  subscription = feed.subscribe(selectors)
  try:
    yield ': subscribed\n\n'
    while True:
      try:
        seq, event = await asyncio.wait_for(subscription.queue.get(), timeout=ping)
      except TimeoutError:
        yield ': ping\n\n'
        continue
      yield f'id: {seq}\ndata: {json.dumps(event, separators=(",", ":"))}\n\n'
      if dropped := subscription.take_dropped():
        yield f'event: dropped\ndata: {json.dumps({"count": dropped})}\n\n'
  finally:
    feed.unsubscribe(subscription)


async def feed_socket(
  ws: JsonSocket,
  queue: 'asyncio.Queue[Event]',
  subscription: Subscription | None,
  *,
  ping: float = PING_INTERVAL,
):
  """Send a websocket its feed events, and its Stream events if it subscribed, until sending fails.

  The feed queue overflowing closes the socket (the publisher does that); the
  Stream queue overflowing only drops Stream events, reported with a
  `dropped` event once it drained.
  """
  if subscription is None:
    while True:
      try:
        event: Event = await asyncio.wait_for(queue.get(), timeout=ping)
      except TimeoutError:
        event = {'t': 'ping'}
      await ws.send_json(to_jsonable_python(event))
  feed = asyncio.ensure_future(queue.get())
  stream = asyncio.ensure_future(subscription.queue.get())
  try:
    while True:
      done, _ = await asyncio.wait(
        {feed, stream}, timeout=ping, return_when=asyncio.FIRST_COMPLETED
      )
      if not done:
        await ws.send_json({'t': 'ping'})
      if feed in done:
        await ws.send_json(to_jsonable_python(feed.result()))
        feed = asyncio.ensure_future(queue.get())
      if stream in done:
        await ws.send_json(stream.result()[1])
        if dropped := subscription.take_dropped():
          await ws.send_json(DroppedEvent(t='dropped', count=dropped))
        stream = asyncio.ensure_future(subscription.queue.get())
  finally:
    feed.cancel()
    stream.cancel()
