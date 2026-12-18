<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><a href="../tutorial/index.md">Tutorial</a></td>
<td align="center"><a href="../concepts/index.md">Concepts</a></td>
<td align="center"><b>Strategies</b></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><a href="../internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# Hedged Maker

> [!NOTE]
> <!-- tldr -->
> `hedged-maker` enters or exits a funding-arbitrage pair between two perp markets of the same asset as a maker. It rests a post-only quote on one market at a fixed edge against the other's price, and hedges each fill on the other market at once.

```bash
# Bid for a 5000 USD long on hl::BTC, 10 bps under lighter::BTC's best bid, hedged short on lighter::BTC
tn engine task start hedged-maker btc -p market=hl::BTC -p hedge=lighter::BTC -p side=buy -p size=5000 -p slice=500 -p edge_bps=10
```

> [!IMPORTANT]
> The strategy treats its two markets on the account as its own. Don't hold other positions or orders on `market` or `hedge` in that account while it runs: it reads both positions when it starts and follows them through its own fills, hedges on `hedge` whatever leaves them unmatched, and cancels every open order on `market` when it starts and stops.

## Params

| Param | Default | What it is |
| --- | --- | --- |
| `market` | required | Market it quotes on |
| `hedge` | required | Market where each fill on `market` is hedged, with IOC orders |
| `side` | required | `buy` or `sell` on `market` |
| `size` | required | Position on `market` to stop at, as notional in `side`'s direction, in quote at the current price |
| `slice` | required | Notional of the quote, in quote |
| `edge_bps` | `10` | Quote this far better than `hedge`'s best price, in basis points |
| `requote_bps` | `2` | Move the quote once its price is this far from where it should be, in basis points |
| `slippage` | `0.005` | Worst hedge price, as a fraction beyond `hedge`'s best price (`0.005` is 0.5%) |
| `margin_fraction` | `0.5` | Share of each venue's equity it may tie up as margin; it opens nothing beyond |
| `max_margin_ratio` | `0.5` | Stop opening while either venue's maintenance margin is above this share of its equity (`1` is liquidation) |

The edge is gross: set `edge_bps` above the maker fee on `market` plus the taker fee on `hedge`, plus what you want to earn.

## States and Streams

| Member | What it is |
| --- | --- |
| `orders` | The resting quote, if any: id, price, signed quantity |
| `paused` | Why it is not opening (tight margin); empty while it may |
| `fills` (Stream) | Fills on both markets, with price, signed quantity, maker flag and time |

## How it behaves

1. On every book of `hedge` it works out the quote: buying, `edge_bps` under `hedge`'s best bid, rounded down to the tick; selling, `edge_bps` over its best ask, rounded up. A quote already resting within `requote_bps` of that price stays; otherwise it is cancelled and placed again, post-only. A post-only quote that would cross `market`'s book is refused by the venue and tried again on the next book.
2. The quote is `slice` worth, cut to what is left of `size` and to the [margin limits](hedged_taker.md#margin), which are the same as `hedged-taker`'s. `size` is a target position, read from the venue at start and then moved by each fill, so a restart carries on from what the account holds; the other `side` with a lower `size` exits.
3. Each fill of the quote is hedged at once on `hedge`, as described in [Hedging](hedged_taker.md#hedging). After any fill the quote is replaced on the next book, and none rests while a fill is not hedged; `orders` follows.
4. Starting and stopping the task cancel every open order on `market` (on stop, twice half a second apart, for a quote that was on its way), so a quote left by a killed engine goes at the next start.

## Source

`tribulnation/strategies/hedged_maker.py`:

```python
"""Hedged maker: quote one perp market at a fixed edge against another's price, and hedge each fill on the other at once."""

from contextlib import suppress
from decimal import Decimal

from tribulnation.engine import Process, RestartPolicy, State
from tribulnation.sdk import OrderNotFound, OrderRejected
from tribulnation.sdk.market import Book, Order, OrderState

from tribulnation.strategies.hedge import BPS, Hedged, HedgedParams


class HedgedMakerParams(HedgedParams):
  """The two markets, the direction, the edge to quote at, and the size and margin limits."""

  edge_bps: Decimal = Decimal(10)
  """Quote this far better than the hedge market's best price, in basis points."""
  requote_bps: Decimal = Decimal(2)
  """Move the quote once its price is this far from where it should be, in basis points."""


class HedgedMaker(Hedged[HedgedMakerParams], name='hedged-maker'):
  """Rest a post-only quote of `slice` on `market`, `edge_bps` better than `hedge`'s best price, until the position reaches `size`; each fill is hedged on `hedge` at once."""

  Params = HedgedMakerParams
  restart = RestartPolicy(on='error', delay=5.0)
  orders = State[tuple[OrderState, ...]](())
  """The resting quote, if any."""

  @Process.loop()
  async def quote(self):
    """Requote on every book of `hedge`."""
    await self.live.wait()
    async with self.hedge.depth_stream(levels=1) as books:
      async for book in books:
        await self.requote(book)

  async def requote(self, book: Book):
    """Keep the quote while nothing filled and it is within `requote_bps` of its price; else replace it, or cancel it while out of limits."""
    price = qty = None
    if best := book.bids if self.sign > 0 else book.asks:
      price = self.edge_price(best[0].price, self.params.edge_bps)
      qty = await self.order_qty(price)
    current = self.orders()
    if price and qty and current and self.held[self.market.id] == self.quoted_at:
      if abs(current[0].price - price) * BPS <= price * self.params.requote_bps:
        return
    await self.cancel()
    if price and qty:
      await self.place(price=price, qty=self.sign * qty)

  async def place(self, *, price: Decimal, qty: Decimal):
    """Place a post-only quote of signed `qty` at `price` and publish it in `orders`."""
    order: Order = {'qty': qty, 'price': price, 'type': 'POST_ONLY'}
    held = self.held[self.market.id]
    try:
      response = await self.market.place_order(order)
    except OrderRejected as e:
      self.log.debug('quote at %s rejected: %s', price, e)
    else:
      quote = OrderState(
        id=response.id, price=price, qty=qty, filled_qty=Decimal(0), active=True
      )
      self.orders.set((quote,))
      self.quoted_at = held
      """Position on `market` when the quote was placed; it is replaced after any fill."""

  async def cancel(self):
    """Cancel the resting quote, if any."""
    for order in self.orders():
      with suppress(OrderNotFound):
        await self.market.cancel_order(order.id)
    self.orders.set(())
```

`tribulnation/strategies/hedge.py`, shared with [`hedged-taker`](hedged_taker.md):

```python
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
```

<!-- next -->

---

← [Hedged Taker](hedged_taker.md) · **Next:** [Reference](../reference/index.md) →

<!-- /next -->
