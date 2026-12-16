"""Book and fill streams of one simulated market, with their stream faults (stall, drop, lag, outage)."""

from typing_extensions import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
import asyncio
import heapq
import time

from tribulnation.sdk import NetworkError
from tribulnation.sdk.core import OverflowPolicy, StreamInbox
from tribulnation.sdk.market import Book, Trade

from .faults import FaultKind, Faults, StreamName


@dataclass(eq=False)
class Feed:
  """What both streams of a market share: its scope for faults, and stalls."""

  account: str
  market: str
  faults: Faults
  stalled_until: float = 0.0
  """`time.monotonic()` until which a stall holds messages back."""

  def picked(self, kind: FaultKind, stream: StreamName, /) -> bool:
    """Whether a fault of `kind` fires on this message."""
    method = f'{stream}_stream'
    return (
      self.faults.pick(
        kind,
        account=self.account,
        market=self.market,
        method=method,
        stream=stream,
      )
      is not None
    )

  def stall(self, stream: StreamName, /) -> float | None:
    """Until when this message is held back by a stall, starting one if a stall fault fires."""
    now = time.monotonic()
    if now < self.stalled_until:
      return self.stalled_until
    elif (
      fault := self.faults.pick(
        'stall',
        account=self.account,
        market=self.market,
        method=f'{stream}_stream',
        stream=stream,
      )
    ) is not None:
      self.stalled_until = now + fault.seconds
      return self.stalled_until


@dataclass(eq=False)
class DepthFeed(Feed):
  """The merged book, to every subscriber, every tick and after every order change."""

  book: Callable[[int | None], Book] = field(kw_only=True)
  """The current book, trimmed to a number of levels."""
  subscribers: list[tuple[StreamInbox[Book], int | None]] = field(
    default_factory=list[tuple[StreamInbox[Book], 'int | None']]
  )

  @asynccontextmanager
  async def subscribe(
    self, *, levels: int | None, queue_size: int, overflow: OverflowPolicy
  ) -> AsyncIterator[StreamInbox[Book]]:
    """Subscribe; the current book arrives first.

    Raises:
      NetworkError: An outage covers the stream.
    """
    if self.picked('outage', 'depth'):
      raise NetworkError(f'sim: {self.market} depth stream unreachable')
    inbox = StreamInbox[Book].new(queue_size, overflow)
    entry = (inbox, levels)
    self.subscribers.append(entry)
    inbox.push(self.book(levels))
    try:
      yield inbox
    finally:
      with suppress(ValueError):
        self.subscribers.remove(entry)
      inbox.close()

  def publish(self):
    """Push the current book, unless a fault drops, stalls or cuts the stream."""
    if not self.subscribers:
      return
    if self.picked('outage', 'depth') or self.picked('drop', 'depth'):
      self.fail(NetworkError(f'sim: {self.market} depth stream dropped'))
    elif self.stall('depth') is None:
      for entry in list(self.subscribers):
        inbox, levels = entry
        if not inbox.push(self.book(levels)):
          self.subscribers.remove(entry)

  def fail(self, exc: Exception, /):
    """End every subscription with `exc`."""
    for inbox, _ in self.subscribers:
      inbox.fail(exc)
    self.subscribers.clear()


@dataclass(eq=False)
class Subscriber:
  """A fill subscriber, and when its latest fill is due, so lags never reorder."""

  inbox: StreamInbox[Trade]
  last: float = 0.0


@dataclass(eq=False)
class TradesFeed(Feed):
  """The account's fills on the market, in order, each to the subscribers at its time."""

  subscribers: list[Subscriber] = field(default_factory=list[Subscriber])
  pending: list[tuple[float, int, Subscriber, Trade]] = field(
    default_factory=list[tuple[float, int, Subscriber, Trade]]
  )
  """Heap of fills held back by a lag or a stall."""
  queued: int = 0
  delivery: 'asyncio.Task[None] | None' = None

  @asynccontextmanager
  async def subscribe(
    self, *, queue_size: int, overflow: OverflowPolicy
  ) -> AsyncIterator[StreamInbox[Trade]]:
    """Subscribe to fills from now on.

    Raises:
      NetworkError: An outage covers the stream.
    """
    if self.picked('outage', 'trades'):
      raise NetworkError(f'sim: {self.market} trades stream unreachable')
    subscriber = Subscriber(StreamInbox[Trade].new(queue_size, overflow))
    self.subscribers.append(subscriber)
    try:
      yield subscriber.inbox
    finally:
      with suppress(ValueError):
        self.subscribers.remove(subscriber)
      subscriber.inbox.close()

  def publish(self, trade: Trade, /):
    """Deliver `trade` now, or when a lag or stall lets it through; a drop fails the subscribers."""
    if not self.subscribers:
      return
    if self.picked('outage', 'trades') or self.picked('drop', 'trades'):
      self.fail(NetworkError(f'sim: {self.market} trades stream dropped'))
      return
    now = time.monotonic()
    due = self.stall('trades') or now
    if (
      lag := self.faults.pick(
        'trades_lag',
        account=self.account,
        market=self.market,
        method='trades_stream',
        stream='trades',
      )
    ) is not None:
      due = max(due, now + lag.seconds)
    for subscriber in list(self.subscribers):
      at = max(due, subscriber.last)
      subscriber.last = at
      if at <= now:
        self.push(subscriber, trade)
      else:
        self.queued += 1
        heapq.heappush(self.pending, (at, self.queued, subscriber, trade))
    if self.pending and (self.delivery is None or self.delivery.done()):
      self.delivery = asyncio.create_task(
        self.deliver(), name=f'sim:{self.market}:fills'
      )

  def heartbeat(self):
    """Fail the subscribers if an outage started (checked every tick, fills or not)."""
    if self.subscribers and self.picked('outage', 'trades'):
      self.fail(NetworkError(f'sim: {self.market} trades stream unreachable'))

  def push(self, subscriber: Subscriber, trade: Trade, /):
    """Hand `trade` to one subscriber; one that overflowed is dropped."""
    if subscriber in self.subscribers and not subscriber.inbox.push(trade):
      self.subscribers.remove(subscriber)

  async def deliver(self):
    """Deliver held fills as they come due."""
    while self.pending:
      at = self.pending[0][0]
      if (wait := at - time.monotonic()) > 0:
        await asyncio.sleep(wait)
      while self.pending and self.pending[0][0] <= time.monotonic():
        _, _, subscriber, trade = heapq.heappop(self.pending)
        self.push(subscriber, trade)

  def fail(self, exc: Exception, /):
    """End every subscription with `exc`; fills held for them are lost."""
    for subscriber in self.subscribers:
      subscriber.inbox.fail(exc)
    self.subscribers.clear()
    self.pending.clear()

  async def close(self):
    """Stop delivering held fills."""
    if self.delivery is not None:
      self.delivery.cancel()
      with suppress(asyncio.CancelledError):
        await self.delivery
