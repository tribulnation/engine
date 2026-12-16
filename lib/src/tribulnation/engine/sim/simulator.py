"""`SimMarkets`: the simulated venue as a `TradingMarkets` root, with its clock, read history and scenario controls."""

from typing_extensions import (
  Any,
  AsyncIterator,
  Callable,
  Iterable,
  Mapping,
  Sequence,
  TypeVar,
)
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import asyncio
import logging
import random
import time

from tribulnation.sdk import TradingMarkets
from tribulnation.sdk.market import OrderState, PerpCollateral, PerpPosition, Trade

from .config import SimConfig
from .events import Cancelled, Event, FaultApplied, Fill, Placed
from .faults import CallKind, Effects, Fault, Faults
from .funding import Funding, rate_source
from .matching import Exchange
from .prices import price_source
from .streams import DepthFeed, TradesFeed
from .market import SimMarket
from .venue import SimVenue

T = TypeVar('T')
HISTORY = 120.0
"""Seconds of positions, open orders and pools kept for lagged reads"""
log = logging.getLogger(__name__)


@dataclass(frozen=True, eq=False)
class Feeds:
  """The two streams of a market."""

  depth: DepthFeed
  trades: TradesFeed


def lagged(history: 'deque[tuple[float, T]]', lag: float, /) -> T:
  """The latest value sampled at least `lag` seconds ago, or the oldest kept."""
  cutoff = time.monotonic() - lag
  return next((value for at, value in reversed(history) if at <= cutoff), history[0][1])


class SimMarkets(TradingMarkets):
  """Every simulated account, behind the SDK's `TradingMarkets` interface.

  Processes use it as `self.sdk` unchanged. Entering it starts the clock (prices,
  crowd books, fills of resting orders, funding settlements); scenarios steer it
  with `set_mid`, `set_basis`, `set_position`, `pause`, `set_volatility`,
  `set_book`, `set_funding` and `faults`, and read `events`, `exposure`,
  `resting` and `funding`.

  Examples:
    ```python
    async with SimMarkets(load_sim('engine.sim.toml')) as sim:
      async with Runtime(sim) as runtime:
        ...
    ```
  """

  def __init__(self, config: SimConfig, /):
    self.config = config
    self.rng = random.Random(config.seed)
    self.engine = Exchange(config, rng=self.rng)
    self.prices = {asset: price_source(c) for asset, c in config.assets.items()}
    seed = None if config.seed is None else config.seed + 1
    self.faults = Faults(rng=random.Random(seed), on_applied=self.applied)
    self.faults.load(config.faults)
    self.feeds = {
      id: Feeds(
        depth=DepthFeed(
          market.account,
          id,
          self.faults,
          book=lambda levels, id=id: self.engine.book(id, levels=levels),
        ),
        trades=TradesFeed(market.account, id, self.faults),
      )
      for id, market in self.engine.markets.items()
    }
    self.adapters: dict[str, SimMarket] = {}
    self.positions = {id: deque[tuple[float, PerpPosition]]() for id in self.feeds}
    self.listings = {id: deque[tuple[float, list[OrderState]]]() for id in self.feeds}
    self.pools = {
      id: deque[tuple[float, PerpCollateral]]() for id in self.engine.accounts
    }
    self.dirty: set[str] = set()
    """Markets whose book changed since streams last got it."""
    self.fills: dict[str, list[Trade]] = {id: [] for id in self.feeds}
    """Every fill of each market, in order, for `trades_history`."""
    self.started = time.monotonic()
    self.epoch = datetime.now(timezone.utc)
    """UTC wall time of `started`: funding settlement times count from it."""
    self.funding_rng = random.Random(None if config.seed is None else config.seed + 2)
    """Draws of the funding processes, apart from `rng` so prices don't depend on them."""
    self.funding = {
      id: Funding(
        rate_source(market.config.funding),
        interval=market.config.funding.interval,
        epoch=self.epoch,
      )
      for id, market in self.engine.markets.items()
    }
    """Each market's funding rate, settlement clock and settled history."""
    self.paused = False
    """Prices, crowd regenerations and crowd fills of resting orders are frozen."""
    self.clock: asyncio.Task[None] | None = None
    self.engine.listeners.append(self.on_event)
    self.sample()

  def resources(self) -> Iterable[Any]:
    yield from super().resources()
    yield self.running()

  @asynccontextmanager
  async def running(self) -> AsyncIterator['SimMarkets']:
    """Run the clock while entered."""
    self.clock = asyncio.create_task(self.ticking(), name='sim:clock')
    try:
      yield self
    finally:
      self.clock.cancel()
      await asyncio.gather(self.clock, return_exceptions=True)
      await self.faults.close()
      for feeds in self.feeds.values():
        await feeds.trades.close()

  # TradingMarkets

  async def venue(self, id: str, /) -> SimVenue:
    if id in self.engine.accounts:
      return SimVenue(self, id)
    else:
      raise ValueError(f'No account found for venue id: {id}')

  async def venues(self) -> Sequence[str]:
    return list(self.engine.accounts)

  def market_of(self, account: str, symbol: str, /) -> SimMarket:
    """The SDK market of `account` trading `symbol`.

    Raises:
      ValueError: The account has no such market.
    """
    id = f'{account}:perp:{symbol}'
    if id not in self.engine.markets:
      raise ValueError(f'sim: unknown market {id!r}')
    return self.adapters.setdefault(id, SimMarket(self, account, symbol))

  async def call(
    self,
    apply: Callable[[Effects], T],
    *,
    account: str,
    market: str | None,
    method: str,
    kind: CallKind,
  ) -> T:
    """Run a venue call through the faults with the account's latency; books go out once it applied."""
    config = self.engine.accounts[account].config

    def applied(effects: Effects) -> T:
      try:
        return apply(effects)
      finally:
        self.flush()

    return await self.faults.call(
      applied,
      account=account,
      market=market,
      method=method,
      kind=kind,
      latency=config.latency,
      jitter=config.jitter,
    )

  # Clock

  async def ticking(self):
    """Step prices every `tick` seconds; a failing step is logged, not fatal."""
    last = time.monotonic()
    while True:
      await asyncio.sleep(self.config.tick)
      now = time.monotonic()
      try:
        self.step(elapsed=now - self.started, dt=now - last)
      except Exception:
        log.exception('sim: tick failed')
      last = now

  def step(self, *, elapsed: float, dt: float):
    """Move every asset's mid and funding rate, regenerate the crowds, fill what they reach, settle the funding due, publish.

    While paused, mids and rates stay put, but funding still settles when due.
    Scripted jumps that fell due while paused apply at the first step after.
    """
    if not self.paused:
      mids = {
        asset: source.step(elapsed=elapsed, dt=dt, rng=self.rng)
        for asset, source in self.prices.items()
      }
      self.engine.tick(mids)
    self.settle(elapsed=elapsed, dt=dt)
    self.publish()

  def settle(self, *, elapsed: float, dt: float):
    """Move every market's funding rate (unless paused) and book the settlements due by `elapsed` seconds after start."""
    for id, funding in self.funding.items():
      market = self.engine.markets[id]
      account = self.engine.accounts[market.account]
      funding.advance(
        market,
        account,
        elapsed=elapsed,
        dt=dt,
        rng=self.funding_rng,
        paused=self.paused,
      )

  def publish(self):
    """Send every book, check trade streams for outages, and sample the history."""
    for feeds in self.feeds.values():
      feeds.depth.publish()
      feeds.trades.heartbeat()
    self.dirty.clear()
    self.sample()

  def flush(self):
    """Send the books that changed, and sample the history."""
    for id in self.dirty:
      self.feeds[id].depth.publish()
    self.dirty.clear()
    self.sample()

  def on_event(self, event: Event, /):
    """Record fills and feed them to the trade streams; note books that changed."""
    if isinstance(event, Fill):
      config = self.engine.accounts[event.account].config
      trade = Trade(
        id=event.trade_id,
        order_id=event.order_id if config.trade_ids in ('both', 'order') else None,
        client_order_id=(
          event.client_id if config.trade_ids in ('both', 'client') else None
        ),
        price=event.price,
        qty=event.side * event.qty,
        time=event.executed,
        maker=event.maker,
        fee=Trade.Fee(amount=event.fee, asset=config.quote),
      )
      self.fills[event.market].append(trade)
      self.feeds[event.market].trades.publish(trade)
    if isinstance(event, (Fill, Placed, Cancelled)):
      self.dirty.add(event.market)

  def applied(self, fault: Fault, account: str, market: str | None, method: str):
    """Log a fault application as an event."""
    self.engine.record(
      FaultApplied(
        time=time.monotonic(),
        kind=fault.kind,
        account=account,
        market=market,
        method=method,
      )
    )

  # History, for lagged reads

  def sample(self):
    """Record every position, open order list and pool as of now."""
    now, engine = time.monotonic(), self.engine
    for id in self.feeds:
      keep(self.positions[id], now, engine.position(id))
      keep(self.listings[id], now, engine.open_orders(id))
    for id in engine.accounts:
      keep(self.pools[id], now, engine.collateral(id))

  def position_at(self, market: str, /, *, lag: float = 0.0) -> PerpPosition:
    """A market's position now, or as sampled `lag` seconds ago."""
    if lag > 0:
      return lagged(self.positions[market], lag)
    else:
      return self.engine.position(market)

  def orders_at(self, market: str, /, *, lag: float = 0.0) -> list[OrderState]:
    """A market's open orders now, or as sampled `lag` seconds ago."""
    if lag > 0:
      return lagged(self.listings[market], lag)
    else:
      return self.engine.open_orders(market)

  def collateral_at(self, account: str, /, *, lag: float = 0.0) -> PerpCollateral:
    """An account's pool now, or as sampled `lag` seconds ago."""
    if lag > 0:
      return lagged(self.pools[account], lag)
    else:
      return self.engine.collateral(account)

  # Scenario controls and reads

  @property
  def events(self) -> list[Event]:
    """The event log, oldest first."""
    return self.engine.events

  @property
  def market_ids(self) -> list[str]:
    """Every simulated market id, `<account>:perp:<symbol>`."""
    return list(self.engine.markets)

  def exposure(self, market: str, /) -> Decimal:
    """A market's signed position now, in asset units."""
    return self.engine.position(market).size

  def resting(self, market: str, /) -> list[OrderState]:
    """A market's active orders now."""
    return self.engine.open_orders(market)

  def mid(self, market: str, /) -> Decimal:
    """A market's mid now."""
    return self.engine.market(market).mid

  def set_mid(self, asset: str, mid: Decimal, /):
    """Jump an asset's mid now; its markets regenerate around it at once."""
    self.prices[asset].set(mid)
    self.regenerate()

  def set_basis(self, market: str, basis: Decimal, /):
    """Offset a market's mid from its asset's by `basis` (relative), from now on."""
    self.engine.market(market).basis = basis
    self.regenerate()

  def set_position(self, market: str, size: Decimal, /):
    """Set a market's position outright, entered at its mid (before tasks start)."""
    self.engine.set_position(market, size)
    self.sample()

  def pause(self, paused: bool, /):
    """Freeze (or unfreeze) prices, crowd regenerations and crowd fills of resting orders.

    Books still go out every tick. IOCs keep consuming the frozen crowd, and
    `set_mid` and `regenerate` still apply (and fill the resting orders they reach).
    """
    self.paused = paused

  def set_volatility(self, asset: str, volatility: Decimal, /):
    """Walk an asset's mid with `volatility` from now on."""
    self.prices[asset].set_volatility(volatility)

  def set_book(self, market: str, changes: Mapping[str, Any], /):
    """Change a market's crowd settings (`config.BOOK_FIELDS`), then regenerate.

    Raises:
      ValueError: An unknown market, field or invalid value; nothing changed.
    """
    self.engine.market(market).configure(changes)
    self.regenerate()

  def set_funding(self, market: str, rate: Decimal, /):
    """Set a market's funding rate per settlement now; a schedule or process continues from it.

    Raises:
      ValueError: An unknown market.
    """
    if (funding := self.funding.get(market)) is not None:
      funding.source.set(rate)
    else:
      raise ValueError(f'sim: unknown market {market!r}')

  def regenerate(self):
    """Regenerate every crowd around the current mids and publish."""
    self.engine.tick({asset: source.mid for asset, source in self.prices.items()})
    self.publish()


def keep(history: 'deque[tuple[float, T]]', now: float, value: T, /):
  """Append a sample, dropping those older than `HISTORY` (one is always kept)."""
  history.append((now, value))
  while len(history) > 1 and history[0][0] < now - HISTORY:
    history.popleft()
