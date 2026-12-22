"""Shared base of the hedged strategies: trade one perp market and hedge every fill on another.

A task treats its two markets on the account as its own. It cancels the open orders on
`market` when it starts and stops, caps the position on `market` at `max_notional`, trades
on `hedge` whatever leaves the two positions unmatched with confirmed `MARKET` orders, and
stops once the position is at the cap and hedged.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
import asyncio

from typing_extensions import AsyncIterable, Literal, TypeVar

from tribulnation.engine import BaseParams, MarketId, Process, State, StopReason, Stream
from tribulnation.sdk import OrderRejected
from tribulnation.sdk.market import Order, OrderResponse, PerpMarket, Trade

BPS = Decimal(10_000)
CONFIRM = timedelta(seconds=5)
"""How long a `MARKET` order may take to report its final fill; an order still in flight `RETRY` later pauses the task."""
RETRY = 1.0
"""Seconds between reads while an order is in flight, and before a hedge that did not fill whole is tried again."""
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
  max_notional: Decimal
  """Position on `market` to stop at, as notional in `side`'s direction at the current price, in `market`'s quote currency."""
  order_notional: Decimal
  """Notional of each order, in `market`'s quote currency."""
  slippage_bps: Decimal = Decimal(50)
  """Worst hedge price, in basis points beyond the hedge market's best price (50 is 0.5%)."""
  edge_bps: Decimal = Decimal(10)
  """Trade only at prices this far better than the hedge market's best price after both legs' fees, in basis points."""
  max_margin_ratio: Decimal = Decimal('0.5')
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
  """Why it opens no new risk, e.g. tight margin; `None` while it may."""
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
    ours = await self.market.position()
    self.sign = 1 if p.side == 'buy' else -1
    if self.maker:
      fee = fees.maker_buy if self.sign > 0 else fees.maker_sell
    else:
      fee = fees.taker_buy if self.sign > 0 else fees.taker_sell
    self.fee = fee + (hedge_fees.taker_sell if self.sign > 0 else hedge_fees.taker_buy)
    """Fee rate of an order on `market` plus that of its hedge."""
    self.position = ours.size
    """Position on `market`: read at start, then moved by each fill."""
    self.hedged_at: Decimal | None = None
    """Position on `market` when the hedger last read the two positions as hedged; `None` at start and once it hedges."""
    self.overdue: list[str] = []
    """The orders in flight `RETRY` past `CONFIRM`, each as the reason to pause."""
    self.live = asyncio.Event()
    """Set once both trades streams are open."""

  @Process.loop()
  async def watch_fills(self):
    """Publish the fills on both markets."""
    async with self.market.trades_stream() as a, self.hedge.trades_stream() as b:
      self.live.set()
      await asyncio.gather(self.watch(self.market, a), self.watch(self.hedge, b))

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
    """Cancel what rests on `market`, before a hedge is placed; the taker's orders never rest."""

  @Process.loop()
  async def hedger(self):
    """Trade on `hedge` what the two positions leave unmatched, one `MARKET` order in flight at a time and nothing resting on `market` meanwhile, until they read hedged; a read of `market` that stays apart from its fills fails the task."""
    rules, apart = self.hedge_rules, 0.0
    while True:
      ours, theirs, book = await asyncio.gather(
        self.market.position(), self.hedge.position(), self.hedge.depth(levels=1)
      )
      qty = -(ours.size + theirs.size)
      qty -= qty % rules.step_size
      side = 1 if qty > 0 else -1
      best = book.asks if side > 0 else book.bids
      slip = 1 + side * self.params.slippage_bps / BPS
      price = rules.round_price(best[0].price * slip) if best else None
      if price and abs(qty) >= rules.min_qty(price):
        self.hedged_at, apart = None, 0.0
        await self.cancel()
        filled = await self.place(self.hedge, qty=qty, price=price, held=theirs.size)
        if filled != qty:
          self.log.warning('hedge of %s on %s filled %s', qty, self.hedge.id, filled)
          await asyncio.sleep(RETRY)
      elif price and ours.size == self.position:
        self.hedged_at = self.position
        return
      elif price and apart > CONFIRM.total_seconds() + RETRY and not self.overdue:
        # No read lags this long, and a take in flight this long is overdue: a fill on `market` was never counted.
        raise RuntimeError(
          f'position on {self.market.id} reads {ours.size}, its fills add up to {self.position}'
        )
      else:
        apart += RETRY
        await asyncio.sleep(RETRY)

  async def place(
    self, market: PerpMarket, *, qty: Decimal, price: Decimal, held: Decimal
  ) -> Decimal:
    """Place a `MARKET` order of signed `qty` on `market`, no worse than `price`, with its position at `held`, and return its signed fill once `outcome` has it: 0 if rejected. Until then it is in flight, read every `RETRY`; still in flight `RETRY` past `CONFIRM`, whatever it waits for, the task is paused meanwhile, saying what to do."""
    order: Order = {'qty': qty, 'price': price, 'type': 'MARKET'}
    late = CONFIRM.total_seconds() + RETRY
    reason = f'order of {qty} on {market.id} in flight for more than {late:g} s: check both positions, then restart the task'
    alarm = asyncio.get_running_loop().call_later(late, self.report, reason)
    response, filled = None, None
    try:
      try:
        response = await market.place_order(order, confirm=CONFIRM)
      except OrderRejected as e:
        self.log.warning('%s on %s rejected: %s', order, market.id, e)
        return Decimal(0)
      except Exception as e:  # only `OrderRejected` says it was not placed
        self.log.warning('%s on %s may have been placed: %r', order, market.id, e)
      while filled is None:
        try:
          filled = await self.outcome(market, response, qty=qty, held=held)
        except Exception as e:  # a restart would forget the order
          self.log.info('no read of %s on %s: %r', order, market.id, e)
        if filled is None:
          await asyncio.sleep(RETRY)
      return filled.copy_sign(qty)
    finally:
      alarm.cancel()
      if reason in self.overdue:
        self.overdue.remove(reason)
        self.paused.set(self.overdue[0] if self.overdue else None)

  def report(self, reason: str):
    """Pause for an order in flight `RETRY` past `CONFIRM`, logging what to do once."""
    self.overdue.append(reason)
    self.paused.set(self.overdue[0])
    self.log.error('paused: %s', reason)

  async def outcome(
    self,
    market: PerpMarket,
    response: OrderResponse | None,
    *,
    qty: Decimal,
    held: Decimal,
  ) -> Decimal | None:
    """One read of the evidence of an order of signed `qty`, placed with `market`'s position at `held`: its unsigned fill once the position has moved by it, how far the position moved its way if the fill is unknown, or 0 once the venue reports it final with no fill; `None` while in flight. No `response`: the placement failed and the order may exist."""
    filled = response.filled_qty if response else None
    if filled == 0:
      return filled
    else:
      move = (await market.position()).size - held
      if move * qty > 0 and abs(move) >= (filled or 0):
        return filled or abs(move)
      elif response and filled is None:
        state = await market.query_order(response.id)
        if state is not None and not state.active and not state.filled_qty:
          return Decimal(0)

  def left(self, price: Decimal) -> Decimal:
    """Notional still to place on `market` at `price` before the position is at `max_notional`."""
    return self.params.max_notional - self.position * self.sign * price

  def hedged(self) -> bool:
    """Whether the hedger read the two positions as hedged and nothing filled on `market` since."""
    return self.hedged_at == self.position

  async def finish_at_cap(self, price: Decimal):
    """Stop the task once nothing is left of `max_notional` to place at `price` and nothing to hedge."""
    left = self.rules.notional2qty(self.left(price), price=price)
    if left is None and self.hedged():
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
    reason = self.overdue[0] if self.overdue else None
    if reason is None and ratio > p.max_margin_ratio:
      reason = f'margin ratio {ratio:.3f} above {p.max_margin_ratio}'
    if self.paused.update(reason) and reason:
      self.log.warning('paused: %s', reason)
    if reason is None and self.hedged():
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
        'stopped with %s on %s against %s on %s: hedge the rest by hand',
        a.size,
        self.market.id,
        b.size,
        self.hedge.id,
      )
