"""Shared base of the hedged strategies: trade one perp market and keep the position on another opposite it.

A task treats its two markets on the account as its own: it reads both positions at
start and follows them through its fills, `size` caps the position on `market`, every
fill there is hedged on `hedge` at once, and every open order on `market` is cancelled
when the task starts and stops.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import asyncio

from typing_extensions import AsyncIterable, Literal, TypeVar

from tribulnation.engine import BaseParams, MarketId, Process, State, StopReason, Stream
from tribulnation.sdk import OrderRejected
from tribulnation.sdk.market import Order, PerpMarket, Trade

BPS = Decimal(10_000)
SETTLE = 0.5
"""Seconds to let an order's fills arrive on the trades stream before looking at the positions again."""
TTL = timedelta(seconds=2)
"""How old a margin read may be when sizing an order."""


class HedgedParams(BaseParams):
  """The two markets, the direction, and the size and margin limits."""

  market: MarketId
  """Market the strategy trades on, taking or quoting."""
  hedge: MarketId
  """Market where each fill on `market` is hedged, with immediate (IOC) orders."""
  side: Literal['buy', 'sell']
  """Side on `market`; the hedge takes the other side."""
  size: Decimal
  """Position on `market` to stop at, as notional in `side`'s direction, in quote at the current price."""
  slice: Decimal
  """Notional of each order, in quote."""
  slippage: Decimal = Decimal('0.005')
  """Worst hedge price, as a fraction beyond the hedge market's best price (0.005 is 0.5%)."""
  margin_fraction: Decimal = Decimal('0.5')
  """Share of each venue's equity it may tie up as margin; it opens nothing beyond."""
  max_margin_ratio: Decimal = Decimal('0.5')
  """Stop opening while either venue's maintenance margin is above this share of its equity (1 is liquidation)."""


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

  paused = State[str | None](None)
  """Why it is not opening, e.g. tight margin; `None` while it may."""
  fills = Stream[Fill](ui=True)
  """Fills on both markets."""

  async def setup(self):
    self.market = await self.sdk.perp_market(self.params.market)
    self.hedge = await self.sdk.perp_market(self.params.hedge)
    self.rules = await self.market.rules()
    self.hedge_rules = await self.hedge.rules()
    self.sign = 1 if self.params.side == 'buy' else -1
    a, b = [(await m.depth(levels=1)).bids for m in (self.market, self.hedge)]
    if a and b and abs(a[0].price / b[0].price - 1) > Decimal('0.1'):
      raise ValueError(f'priced {a[0].price} and {b[0].price}: not the same unit')
    await self.market.cancel_open_orders()
    self.held = {m.id: (await m.position()).size for m in (self.market, self.hedge)}
    """Position on each market: read at start, then moved by each fill."""
    self.live = asyncio.Event()
    """Set once both trades streams are open; nothing trades before, so no fill is missed."""

  @Process.loop()
  async def watch_fills(self):
    """Follow and publish the fills on both markets; one on `market` wakes the hedger."""
    async with self.market.trades_stream() as a, self.hedge.trades_stream() as b:
      self.live.set()
      await asyncio.gather(self.watch(self.market, a), self.watch(self.hedge, b))

  async def watch(self, market: PerpMarket, trades: AsyncIterable[Trade]):
    """Add each of `market`'s fills to `held` and publish it."""
    async for t in trades:
      self.held[market.id] += t.qty
      self.fills.publish(Fill(market.id, t.price, t.qty, t.maker, t.time))
      if market is self.market:
        self.hedger.wake()

  def unhedged(self) -> Decimal:
    """Signed quantity to trade on `hedge` for its position to be opposite `market`'s, cut to its step size."""
    gap = -(self.held[self.market.id] + self.held[self.hedge.id])
    return gap - gap % self.hedge_rules.step_size

  @Process.loop(every=1.0)
  async def hedger(self):
    """Trade the unhedged quantity on `hedge` with one IOC: at start, after each fill on `market`, and every second while any is left."""
    await self.live.wait()
    if qty := self.unhedged():
      book = await self.hedge.depth(levels=1)
      if best := book.asks if qty > 0 else book.bids:
        price = self.hedge_rules.round_price(
          best[0].price * (1 + Decimal(1).copy_sign(qty) * self.params.slippage)
        )
        if abs(qty) < self.hedge_rules.min_qty(price):
          return  # too small to trade until the next fill
        await self.ioc(self.hedge, {'qty': qty, 'price': price, 'type': 'MARKET'})
      if self.unhedged() == qty:
        self.log.error('hedge of %s on %s not filled; retrying', qty, self.hedge.id)

  async def ioc(self, market: PerpMarket, order: Order):
    """Place an immediate `order` on `market`, then wait `SETTLE` for its fills."""
    try:
      await market.place_order(order)
    except OrderRejected as e:
      self.log.info('%s on %s rejected: %s', order, market.id, e)
    await asyncio.sleep(SETTLE)

  async def order_qty(self, price: Decimal) -> Decimal | None:
    """Base quantity of the next order on `market` at `price`: `slice`, cut to what is left of `size` and to both venues' margin; None while that is under the minimum, margin is tight or a fill is not hedged yet."""
    p = self.params
    room, paused = p.slice, None
    for m in (self.market, self.hedge):
      c = await m.collateral(ttl=TTL)
      keep = (1 - p.margin_fraction) * c.equity
      if c.maintenance_ratio > p.max_margin_ratio:
        paused = (
          f'{m.id} margin ratio {c.maintenance_ratio:.3f} above {p.max_margin_ratio}'
        )
      elif c.free_collateral > keep:
        available = await m.available_notional(ttl=TTL)
        room = min(room, available * (1 - keep / c.free_collateral))
      else:
        room = Decimal(0)
    if self.paused.update(paused) and paused:
      self.log.warning('paused: %s', paused)
    if not paused and abs(self.unhedged()) < self.hedge_rules.min_qty(price):
      held = self.held[self.market.id] * self.sign * price
      return self.rules.notional2qty(min(room, p.size - held), price=price)

  def edge_price(self, price: Decimal, bps: Decimal) -> Decimal:
    """`bps` better than `price` for `side` on `market`, rounded away from it to the tick."""
    edged = price * (1 - self.sign * bps / BPS)
    rules = self.rules
    return rules.trunc_price(edged) if self.sign > 0 else rules.ceil_price(edged)

  async def shutdown(self, reason: StopReason):
    if hasattr(self, 'held'):
      # Cancel again after `SETTLE`, for a quote that was on its way when the loops stopped.
      await self.market.cancel_open_orders()
      await asyncio.sleep(SETTLE)
      await self.market.cancel_open_orders()
      a, b = await asyncio.gather(self.market.position(), self.hedge.position())
      if a.size + b.size:
        self.log.error(
          'stopped with %s on %s against %s on %s: hedge the rest by hand',
          a.size,
          self.market.id,
          b.size,
          self.hedge.id,
        )
