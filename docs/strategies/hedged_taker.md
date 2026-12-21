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

# Hedged Taker

> [!NOTE]
> <!-- tldr -->
> `hedged-taker` enters or exits a funding-arbitrage pair between two perp markets of the same asset. It takes one market while its price beats the other's by an edge, and hedges each fill on the other market.

```bash
# Build a long on hl::BTC worth 5000 in its quote currency, short on lighter::BTC, while hl is at least 10 bps cheaper after fees
tn engine task start hedged-taker btc -p market=hl::BTC -p hedge=lighter::BTC -p side=buy -p max_notional=5000 -p order_notional=500 -p edge_bps=10
# Later, sell it back to flat while hl is at least 5 bps dearer
tn engine task start hedged-taker btc-exit -p market=hl::BTC -p hedge=lighter::BTC -p side=sell -p max_notional=0 -p order_notional=500 -p edge_bps=5
```

> [!IMPORTANT]
> The strategy treats its two markets on the account as its own. Don't hold other positions or orders on `market` or `hedge` in that account while it runs: it reads both positions when it starts, hedges on `hedge` whatever leaves them unmatched, and cancels every open order on `market` when it starts and stops.

> [!NOTE]
> Every order is placed with `place_order(confirm=)` (SDK 5), so its fill is known or explicitly unknown.

## Params

| Param | Default | What it is |
| --- | --- | --- |
| `market` | required | Market it takes on |
| `hedge` | required | Market where each fill on `market` is hedged, with `MARKET` orders |
| `side` | required | `buy` or `sell` on `market` |
| `max_notional` | required | Position on `market` to stop at, as notional in `side`'s direction at the current price, in `market`'s quote currency |
| `order_notional` | required | Notional of each order, in `market`'s quote currency |
| `edge_bps` | `10` | Take only at prices this far better than `hedge`'s best price after fees, in basis points |
| `slippage_bps` | `50` | Worst hedge price, in basis points beyond `hedge`'s best price (`50` is 0.5%) |
| `max_margin_ratio` | `0.5` | Pause while either venue's maintenance margin is above this share of its equity (`1` is liquidation) |

The edge is net of fees: a take also clears the account's taker fees on both legs, read from both venues when the task starts. Set `edge_bps` to what you want to earn per fill.

## States and Streams

| Member | What it is |
| --- | --- |
| `paused` | Why it opens no new risk (tight margin, or a fill it could not confirm); empty while it may |
| `fills` (Stream) | Fills on both markets, with price, signed quantity, maker flag and time |

## How it behaves

1. Every second it reads both books. Buying, it sends a `MARKET` buy on `market` with a worst price `edge_bps` plus both taker fees under `hedge`'s best bid, if `market`'s best ask is at or under it; selling mirrors this. A `MARKET` order never rests and never fills worse than its price, so every fill keeps the edge.
2. Each order is `order_notional` worth, or all that is left of `max_notional` when the rest would be under `market`'s minimum order, cut to the [margin limits](#margin). `max_notional` is a target position: buying with `max_notional = 5000` stops once the long on `market` is worth 5000. Once nothing is left to take and every fill is hedged, the task stops itself, as `stopped`. The position is read from the venue at start, so a restart, or a new task on the same markets, carries on from what the account holds and never trades `max_notional` twice.
3. The order is confirmed: the call waits up to 5 seconds for its final fill, which goes straight to the hedger. No new order goes out while a fill is not hedged.
4. Exits use the same strategy: the other `side`, with `max_notional` the position to stop at. Selling with `max_notional = 0` closes a long; with `max_notional = 2000` it trims it to 2000.

## Hedging

[`hedged-taker`](hedged_taker.md) and [`hedged-maker`](hedged_maker.md) hedge the same way, with the shared module `hedge.py`:

1. **One order per hedge.** At start the unhedged quantity is what leaves the two positions unmatched. Each fill on `market` adds to it: the taker learns its fills from its own confirmed orders, the maker from the trades stream of `market`. The hedger trades it on `hedge` with one `MARKET` order at `hedge`'s best price plus `slippage_bps`, confirmed within 5 seconds, and takes the final fill from the answer. Fills on `hedge` are only published, never counted again, so a hedge is never sent twice.
2. **Partial fills.** A hedge that fills part, or is rejected, leaves the rest; the hedger tries it again a second later, with a warning logged. What is left under `hedge`'s minimum order size waits for the next fill.
3. **Unknown fills.** If an order's fill is still unknown after 5 seconds, the task logs an error, cancels the open orders on `market` and pauses: it neither opens nor hedges until restarted. Check both positions on the venues, then start the task again; it reads them afresh and hedges what is left. Other errors restart the task the same way after 5 seconds.
4. **Stops.** Stopping the task cancels every open order on `market`, twice half a second apart for a quote that was on its way. If the two positions don't match then, it logs an error: start the task again to hedge the rest, or trade it by hand. When it stopped itself at the cap, a mismatch under `hedge`'s minimum order size, which no order can hedge, is logged as info instead. A killed engine runs no cleanup, so the next start cancels what is left on `market` and hedges first.

Positions are matched one for one in base units, so both markets must use the same unit (not PEPE against kPEPE).

## Margin

There is no collateral manager: `max_notional` is the main control, and you keep the collateral on both venues yourself.

1. **Room on both venues.** Each order is cut to the notional both venues can still open.
2. **Safety pause.** Before each order it reads both venues' margin (cached for 2 seconds). While either venue's maintenance margin is above `max_margin_ratio` of its equity, it opens nothing and says why in `paused`. The same check applies to exits: raise `max_margin_ratio` to exit when margin is tight.

## Source

`tribulnation/strategies/hedged_taker.py`:

```python
"""Hedged taker: take one perp market while its price beats another's by an edge, and hedge each fill on the other."""

import asyncio

from tribulnation.engine import Process, RestartPolicy

from tribulnation.strategies.hedge import Hedged, HedgedParams


class HedgedTakerParams(HedgedParams):
  """The two markets, the direction, the edge to take at, and the size and margin limits."""


class HedgedTaker(Hedged[HedgedTakerParams], name='hedged-taker'):
  """Take `order_notional` on `market` whenever its best price beats `hedge`'s by `edge_bps` after fees, until the position reaches `max_notional`; each fill is hedged on `hedge`, and the task stops once all is hedged."""

  Params = HedgedTakerParams
  restart = RestartPolicy(on='error', delay=5.0)

  @Process.loop(every=1.0)
  async def take(self):
    """Take with one confirmed `MARKET` order at the edge price if the limits allow, and hand its fill to the hedger."""
    await self.live.wait()
    book, hedge = await asyncio.gather(
      self.market.depth(levels=1), self.hedge.depth(levels=1)
    )
    ours = book.asks if self.sign > 0 else book.bids
    theirs = hedge.bids if self.sign > 0 else hedge.asks
    if ours and theirs:
      price = self.edge_price(theirs[0].price)
      await self.finish_at_cap(price)
      if (ours[0].price - price) * self.sign <= 0 and (
        qty := await self.order_qty(price)
      ):
        filled = await self.place(self.params.market, qty=self.sign * qty, price=price)
        if filled:
          self.position += filled
          self.unhedged -= filled
          self.hedger.wake()
```

`tribulnation/strategies/hedge.py`, shared with [`hedged-maker`](hedged_maker.md):

```python
"""Shared base of the hedged strategies: trade one perp market and hedge every fill on another.

A task treats its two markets on the account as its own. It cancels the open orders on
`market` when it starts and stops, caps the position on `market` at `max_notional`, hedges
its fills on `hedge` with confirmed `MARKET` orders, and stops once the position is at the cap
and hedged.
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
CONFIRM = timedelta(seconds=5)
"""How long a `MARKET` order may take to report its final fill."""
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
  finished_at: Decimal | None = None
  """Price at which it stopped itself at `max_notional`."""
  paused = State[str | None](None)
  """Why it opens no new risk, e.g. tight margin; `None` while it may."""
  fills = Stream[Fill](ui=True)
  """Fills on both markets."""

  async def setup(self):
    p = self.params
    self.market, self.hedge = await asyncio.gather(
      self.sdk.perp_market(p.market), self.sdk.perp_market(p.hedge)
    )
    # Positions after the cancel, so a leftover quote can't fill unseen in between.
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
    """Position on `market`: read at start, then moved by each fill."""
    self.unhedged = -(ours.size + theirs.size)
    """Signed quantity still to trade on `hedge`."""
    self.stuck: str | None = None
    """Why it stopped hedging and opening until restarted."""
    self.live = asyncio.Event()
    """Set once both trades streams are open."""

  @Process.loop()
  async def watch_fills(self):
    """Publish the fills on both markets."""
    async with self.market.trades_stream() as a, self.hedge.trades_stream() as b:
      self.live.set()
      await asyncio.gather(self.watch(self.market, a), self.watch(self.hedge, b))

  async def watch(self, market: PerpMarket, trades: AsyncIterable[Trade]):
    """Publish each of `market`'s fills, and pass those on `market` to `on_fill`."""
    async for t in trades:
      self.fills.publish(Fill(market.id, t.price, t.qty, t.maker, t.time))
      if market is self.market:
        self.on_fill(t.qty)

  def on_fill(self, qty: Decimal):
    """A fill of signed `qty` on `market` arrived; the taker counts its fills from its orders instead."""

  @Process.loop(every=1.0)
  async def hedger(self):
    """Trade `unhedged` on `hedge` with one confirmed `MARKET` order; a partial fill leaves the rest to the next run."""
    rules = self.hedge_rules
    qty = self.unhedged - self.unhedged % rules.step_size
    if self.stuck or not qty:
      return
    side = 1 if qty > 0 else -1
    book = await self.hedge.depth(levels=1)
    best = book.asks if side > 0 else book.bids
    if not best:
      return
    price = rules.round_price(
      best[0].price * (1 + side * self.params.slippage_bps / BPS)
    )
    if abs(qty) >= rules.min_qty(price):
      filled = await self.place(self.params.hedge, qty=qty, price=price)
      if filled is not None:
        self.unhedged -= filled
        if filled != qty:
          self.log.warning('hedge of %s on %s filled %s', qty, self.hedge.id, filled)

  async def place(self, market: str, *, qty: Decimal, price: Decimal) -> Decimal | None:
    """Place a `MARKET` order of signed `qty`, no worse than `price`, and return its signed fill: 0 if rejected; None if unknown after `CONFIRM`, which makes it stuck."""
    order: Order = {'qty': qty, 'price': price, 'type': 'MARKET'}
    try:
      response = await self.sdk.place_order(market, order, confirm=CONFIRM)
    except OrderRejected as e:
      self.log.warning('%s on %s rejected: %s', order, market, e)
      return Decimal(0)
    if response.filled_qty is None:
      self.stuck = f'fill of {qty} on {market} unknown after {CONFIRM}'
      self.log.error('%s: check both positions, then restart the task', self.stuck)
      await self.market.cancel_open_orders()  # a resting quote could fill unhedged
    else:
      return response.filled_qty.copy_sign(qty)

  def left(self, price: Decimal) -> Decimal:
    """Notional still to place on `market` at `price` before the position is at `max_notional`."""
    return self.params.max_notional - self.position * self.sign * price

  def hedged(self, price: Decimal) -> bool:
    """Whether what is unhedged is under the hedge's minimum at `price`."""
    return abs(self.unhedged) < self.hedge_rules.min_qty(price)

  async def finish_at_cap(self, price: Decimal):
    """Stop the task once nothing is left of `max_notional` to place at `price` and nothing to hedge."""
    left = self.rules.notional2qty(self.left(price), price=price)
    if left is None and self.hedged(price) and not self.stuck:
      self.log.info('position at max_notional and hedged: stopping')
      self.finished_at = price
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
    reason = self.stuck
    if reason is None and ratio > p.max_margin_ratio:
      reason = f'margin ratio {ratio:.3f} above {p.max_margin_ratio}'
    if self.paused.update(reason) and reason:
      self.log.warning('paused: %s', reason)
    if reason is None and self.hedged(price):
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
    """Cancel the quote and log any leg left unhedged: as an error unless it finished with less than the hedge's minimum."""
    # Cancel twice: a quote still on its way when the loops stopped lands in between.
    await self.market.cancel_open_orders()
    await asyncio.sleep(0.5)
    await self.market.cancel_open_orders()
    a, b = await asyncio.gather(self.market.position(), self.hedge.position())
    unhedged = a.size + b.size
    at = self.finished_at
    if unhedged and at and abs(unhedged) < self.hedge_rules.min_qty(at):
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
```

<!-- next -->

---

← [DCA](dca.md) · **Next:** [Hedged Maker](hedged_maker.md) →

<!-- /next -->
