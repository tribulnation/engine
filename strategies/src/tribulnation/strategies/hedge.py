"""Shared base of the hedged strategies: trade one perp market and hedge every fill on another.

A task treats its two markets on the account as its own. It cancels the open orders on
`market` when it starts and stops, caps the position on `market` at `max_notional`, trades
on `hedge` whatever leaves the two positions unmatched with confirmed `MARKET` orders, and
stops once the position is at the cap and hedged.
"""

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import asyncio

from typing_extensions import Annotated, AsyncIterable, Literal, TypeVar

from tribulnation.engine import (
  BaseParams,
  MarketId,
  Process,
  State,
  StopReason,
  Stream,
  Unit,
)
from tribulnation.sdk import OrderRejected, RateLimited
from tribulnation.sdk.market import Book, Order, PerpMarket, Trade

BPS = Decimal(10_000)
CONFIRM = timedelta(seconds=5)
"""How long a `MARKET` order may take to report its final fill."""
TIMEOUT = 10.0
"""Seconds a venue may take to answer an order before its outcome counts as unclear."""
RETRY = 1.0
"""Seconds before trying again after a hedge that did not fill whole, or while `hedge`'s book is empty."""
BACKOFF = 5.0
"""Seconds to leave a venue alone after it rate-limits an order or a stream or call fails."""
RECHECKS = (1.0, 5.0, 5.0)
"""Seconds between reads of positions other than expected, before they are taken as they are: a quick second look, then three reads 5 s apart in all."""
LATE = 60.0
"""Seconds after an order of unclear outcome in which the task does not stop itself, so it still trades back one that lands late."""
RECONCILE = 10.0
"""Seconds between reads of the positions while nothing fills."""
TTL = timedelta(seconds=2)
"""How old a margin read may be when sizing an order."""


class HedgedParams(BaseParams):
  """The two markets, the direction, and the size and margin limits."""

  market: MarketId
  """Market the strategy trades on, taking or quoting."""
  hedge: MarketId
  """Market where each fill on `market` is hedged with a `MARKET` order."""
  side: Literal['buy', 'sell']
  """Side on `market`; the hedge takes the other side."""
  max_notional: Annotated[Decimal, Unit(quote='market')]
  """Position on `market` to stop at, as notional in `side`'s direction at the current price, in `market`'s quote currency."""
  order_notional: Annotated[Decimal, Unit(quote='market')]
  """Notional of each order, in `market`'s quote currency."""
  slippage_bps: Annotated[Decimal, Unit('bps')] = Decimal(50)
  """Worst hedge price, in basis points beyond the hedge market's best price (50 is 0.5%)."""
  edge_bps: Annotated[Decimal, Unit('bps')] = Decimal(10)
  """Trade only at prices this far better than the hedge market's best price after both legs' fees, in basis points."""
  max_margin_ratio: Annotated[Decimal, Unit('%')] = Decimal('0.5')
  """Pause while either venue's maintenance margin is above this share of its equity (1 is liquidation)."""


@dataclass(frozen=True)
class Fill:
  """One fill, on either market."""

  market: str
  price: Decimal
  qty: Decimal
  """Signed base quantity: positive bought, negative sold."""
  maker: bool
  time: datetime | None


P = TypeVar('P', bound=HedgedParams)


class Hedged(Process[P]):
  """Hedge every fill on `market` on `hedge`; subclasses place the orders on `market`."""

  maker = False
  """Whether orders on `market` pay the maker fee, else the taker fee."""
  paused = State[str | None](None)
  """The margin ratio that keeps it from opening new risk; `None` while margin is fine."""
  fills = Stream[Fill](ui=True)
  """Fills on both markets."""

  async def setup(self):
    p = self.params
    self.market, self.hedge = await asyncio.gather(
      self.sdk.perp_market(p.market), self.sdk.perp_market(p.hedge)
    )
    # Position after the cancel, so a leftover quote can't fill unseen in between.
    self.rules, self.hedge_rules, fees, hedge_fees, _ = await asyncio.gather(
      self.market.rules(),
      self.hedge.rules(),
      self.market.fees(),
      self.hedge.fees(),
      self.market.cancel_open_orders(),
    )
    ours, theirs = await asyncio.gather(self.market.position(), self.hedge.position())
    self.sign = 1 if p.side == 'buy' else -1
    if self.maker:
      fee = fees.maker_buy if self.sign > 0 else fees.maker_sell
    else:
      fee = fees.taker_buy if self.sign > 0 else fees.taker_sell
    self.fee = fee + (hedge_fees.taker_sell if self.sign > 0 else hedge_fees.taker_buy)
    """Fee rate of an order on `market` plus that of its hedge."""
    self.position = ours.size
    """Expected position on `market`: read at start, then moved by each fill."""
    self.held = theirs.size
    """Expected position on `hedge`: read at start, then moved by each hedge."""
    self.hedged = False
    """Whether the hedger last read the two positions as hedged, with no take sent and nothing filled on `market` since; nothing opens while it is False."""
    self.unclear_until = 0.0
    """Loop time until which an order of unclear outcome may still land."""
    self.live = asyncio.Event()
    """Set while both trades streams are open."""

  @asynccontextmanager
  async def retried(self):
    """Log an error of a loop's body and cancel the quote, for the loop to run again: ending the task would end the hedger, and forget an order in flight."""
    try:
      yield
    except Exception as e:
      self.log.warning('trying again in %g s: %r', BACKOFF, e)
      self.hedged = False
      await self.cancel()
      await asyncio.sleep(BACKOFF)
      await self.market.cancel_open_orders()  # a quote whose placement failed
      self.hedger.wake()

  @Process.loop(every=1.0)
  async def watch_fills(self):
    """Publish the fills on both markets."""
    async with self.retried():
      try:
        async with self.market.trades_stream() as a, self.hedge.trades_stream() as b:
          self.live.set()
          await asyncio.gather(self.watch(self.market, a), self.watch(self.hedge, b))
      finally:
        self.live.clear()

  async def watch(self, market: PerpMarket, trades: AsyncIterable[Trade]):
    """Publish each of `market`'s fills, pass those on `market` to `on_fill`, and wake the hedger."""
    async for t in trades:
      self.fills.publish(Fill(market.id, t.price, t.qty, t.maker, t.time))
      if market is self.market:
        self.on_fill(t.qty)
      self.hedger.wake()

  def on_fill(self, qty: Decimal):
    """A fill of signed `qty` on `market` arrived; the taker counts its fills from its orders instead."""

  async def cancel(self):
    """Cancel what rests on `market` while the positions don't read hedged; the taker's orders never rest."""

  @Process.loop(every=RECONCILE)
  async def hedger(self):
    """Trade on `hedge` what the two positions leave unmatched, one `MARKET` order at a time with nothing resting on `market`, until they read hedged. Positions other than expected (a read that lags, an order of unclear outcome) are acted on only once they read the same through all `RECHECKS`."""
    async with self.retried():
      seen, waits = None, iter(RECHECKS)
      while True:
        ours, theirs, book = await asyncio.gather(
          self.market.position(), self.hedge.position(), self.hedge.depth(levels=1)
        )
        read = ours.size, theirs.size
        if read != seen:
          seen, waits = read, iter(RECHECKS)
        if read != (self.position, self.held) and (wait := next(waits, None)):
          self.hedged = False
          await self.cancel()
          await asyncio.sleep(wait)
          continue
        self.position, self.held = read
        qty = -(ours.size + theirs.size)
        qty -= qty % self.hedge_rules.step_size
        price = self.hedge_price(book, qty)
        if price and abs(qty) < self.hedge_rules.min_qty(price):
          self.hedged = True
          return
        self.hedged = False
        await self.cancel()
        if price:
          filled = await self.place(self.hedge, qty=qty, price=price)
          self.held += filled
          seen = None
          if filled == qty:
            continue
          self.log.warning('hedge of %s on %s filled %s', qty, self.hedge.id, filled)
        await asyncio.sleep(RETRY)

  def hedge_price(self, book: Book, qty: Decimal) -> Decimal | None:
    """Worst price of a hedge of signed `qty`: `slippage_bps` beyond `book`'s best; None if that side is empty."""
    side = 1 if qty > 0 else -1
    if best := book.asks if side > 0 else book.bids:
      slip = 1 + side * self.params.slippage_bps / BPS
      return self.hedge_rules.round_price(best[0].price * slip)

  async def place(self, market: PerpMarket, *, qty: Decimal, price: Decimal) -> Decimal:
    """Place a `MARKET` order of signed `qty` on `market`, no worse than `price`, and return its signed fill: 0 if refused, all of `qty` if unclear, for the hedger to check against the positions."""
    order: Order = {'qty': qty, 'price': price, 'type': 'MARKET'}
    try:
      async with asyncio.timeout(TIMEOUT):
        response = await market.place_order(order, confirm=CONFIRM)
      filled = response.filled_qty
    except (OrderRejected, RateLimited) as e:
      self.log.warning('%s on %s not placed: %r', order, market.id, e)
      if isinstance(e, RateLimited):
        await asyncio.sleep(BACKOFF)
      return Decimal(0)
    except Exception as e:
      self.log.warning('%s on %s may have been placed: %r', order, market.id, e)
      filled = None
    if filled is None:
      self.unclear_until = asyncio.get_running_loop().time() + LATE
      return qty
    return filled.copy_sign(qty)

  def left(self, price: Decimal) -> Decimal:
    """Notional still to place on `market` at `price` before the position is at `max_notional`."""
    return self.params.max_notional - self.position * self.sign * price

  async def finish_at_cap(self, price: Decimal):
    """Stop the task once nothing is left of `max_notional` to place at `price`, nothing to hedge and no order that may still land."""
    left = self.rules.notional2qty(self.left(price), price=price)
    late = asyncio.get_running_loop().time() < self.unclear_until
    if left is None and self.hedged and not late:
      self.log.info('position at max_notional and hedged: stopping')
      await self.tasks.stop(type(self), self.id)

  async def order_qty(self, price: Decimal) -> Decimal | None:
    """Base quantity of the next order on `market` at `price`: `order_notional`, or all that is left of `max_notional` if the rest would be under the minimum, cut to what both venues can open; None while paused, a hedge is pending or it is under the minimum."""
    p = self.params
    a, b, x, y = await asyncio.gather(
      self.market.collateral(ttl=TTL),
      self.hedge.collateral(ttl=TTL),
      self.market.available_notional(ttl=TTL),
      self.hedge.available_notional(ttl=TTL),
    )
    ratio = max(a.maintenance_ratio, b.maintenance_ratio)
    tight = ratio > p.max_margin_ratio
    reason = f'margin ratio {ratio:.3f} above {p.max_margin_ratio}' if tight else None
    if self.paused.update(reason) and reason:
      self.log.warning('paused: %s', reason)
    if not tight and self.hedged:
      left = self.left(price)
      notional = min(p.order_notional, x, y)
      if self.rules.notional2qty(left - notional, price=price) is None:
        notional = min(left, x, y)
      return self.rules.notional2qty(notional, price=price)

  def edge_price(self, price: Decimal) -> Decimal:
    """`edge_bps` better than `price` for `side` on `market` after both legs' fees, rounded away from it to the tick."""
    edged = price * (1 - self.sign * (self.params.edge_bps / BPS + self.fee))
    rules = self.rules
    return rules.trunc_price(edged) if self.sign > 0 else rules.ceil_price(edged)

  async def shutdown(self, reason: StopReason):
    """Cancel the quote and log any leg left unhedged: as an error unless it is under the hedge's minimum."""
    # Fail within `shutdown_timeout`: past it, the engine does not restart the task.
    async with asyncio.timeout(self.shutdown_timeout - 2):
      # Cancel twice: a quote still on its way when the loops stopped lands in between.
      await self.market.cancel_open_orders()
      await asyncio.sleep(0.5)
      await self.market.cancel_open_orders()
      a, b, book = await asyncio.gather(
        self.market.position(), self.hedge.position(), self.hedge.depth(levels=1)
      )
    unhedged = a.size + b.size
    best = book.asks or book.bids
    if unhedged and best and abs(unhedged) < self.hedge_rules.min_qty(best[0].price):
      self.log.info(
        '%s on %s left unhedged, under its minimum', -unhedged, self.hedge.id
      )
    elif unhedged:
      self.log.error(
        'stopped with %s on %s against %s on %s: the next start hedges the rest',
        a.size,
        self.market.id,
        b.size,
        self.hedge.id,
      )
