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
> `hedged-taker` enters or exits a funding-arbitrage pair between two perp markets of the same asset. It takes one market with IOC orders while its price beats the other's by an edge, and hedges each fill on the other market at once.

```bash
# Build a 5000 USD long on hl::BTC, short on lighter::BTC, while hl is at least 10 bps cheaper
tn engine task start hedged-taker btc -p market=hl::BTC -p hedge=lighter::BTC -p side=buy -p size=5000 -p slice=500 -p min_edge_bps=10
# Later, sell it back to flat while hl is at least 5 bps dearer
tn engine task start hedged-taker btc-exit -p market=hl::BTC -p hedge=lighter::BTC -p side=sell -p size=0 -p slice=500 -p min_edge_bps=5
```

> [!IMPORTANT]
> The strategy treats its two markets on the account as its own. Don't hold other positions or orders on `market` or `hedge` in that account while it runs: it reads both positions when it starts and follows them through its own fills, hedges on `hedge` whatever leaves them unmatched, and cancels every open order on `market` when it starts and stops.

## Params

| Param | Default | What it is |
| --- | --- | --- |
| `market` | required | Market it takes on |
| `hedge` | required | Market where each fill on `market` is hedged, with IOC orders |
| `side` | required | `buy` or `sell` on `market` |
| `size` | required | Position on `market` to stop at, as notional in `side`'s direction, in quote at the current price |
| `slice` | required | Notional of each order, in quote |
| `min_edge_bps` | `10` | Take only at prices at least this far better than `hedge`'s best price, in basis points |
| `every` | `PT1S` | Time between looks at the two books |
| `slippage` | `0.005` | Worst hedge price, as a fraction beyond `hedge`'s best price (`0.005` is 0.5%) |
| `margin_fraction` | `0.5` | Share of each venue's equity it may tie up as margin; it opens nothing beyond |
| `max_margin_ratio` | `0.5` | Stop opening while either venue's maintenance margin is above this share of its equity (`1` is liquidation) |

The edge is gross: set `min_edge_bps` above the taker fees of both legs plus what you want to earn.

## States and Streams

| Member | What it is |
| --- | --- |
| `paused` | Why it is not opening (tight margin); empty while it may |
| `fills` (Stream) | Fills on both markets, with price, signed quantity, maker flag and time |

## How it behaves

1. Every `every` it reads both books. Buying, it sends an IOC buy on `market` with a limit `min_edge_bps` under `hedge`'s best bid, if `market`'s best ask is at or under it; selling mirrors this. The IOC fills only at prices that keep the edge.
2. Each order is `slice` worth, cut to what is left of `size` and to the [margin limits](#margin). `size` is a target position: buying with `size = 5000` stops once the long on `market` is worth 5000. The position is read from the venue at start and then moved by each fill, so a restart, or a new task on the same markets, carries on from what the account holds and never trades `size` twice. After each IOC it waits half a second for the fills to arrive before it looks again.
3. Exits use the same strategy: the other `side`, with `size` the position to stop at. Selling with `size = 0` closes a long; with `size = 2000` it trims it to 2000.

## Hedging

[`hedged-taker`](hedged_taker.md) and [`hedged-maker`](hedged_maker.md) hedge the same way, with the shared module `hedge.py`:

1. **Each fill.** Both positions are read from the venue at start; from then on each fill on either market, from the trades streams, moves them. The hedger trades the difference on `hedge` with an IOC at `hedge`'s best price plus `slippage`, so that the position on `hedge` is opposite the one on `market`. It runs at start and after every fill on `market`, and waits half a second after each IOC for its fills before it looks again. What is left under `hedge`'s minimum order size waits for the next fill.
2. **Retries.** An IOC that fills nothing (rejected, or an empty book) is retried every second with an error logged. No new order goes out on `market` while a fill is not hedged.
3. **Stops.** Stopping the task cancels every open order on `market`, twice half a second apart for a quote that was on its way. If the two positions don't match then, for example because the hedge venue kept rejecting, it logs an error: start the task again to hedge the rest, or trade it by hand. A killed engine runs no cleanup, so the next start cancels what is left on `market` and hedges first.
4. **Same unit.** Positions are matched one for one in base units, so at start it refuses two markets priced more than 10% apart, such as PEPE against kPEPE (1000 PEPE per contract). The task then restarts with the same error until you fix its params.

## Margin

There is no collateral manager: `size` is the main control, and you keep the collateral on both venues yourself.

1. **Share of equity.** Each order is cut so that, on both venues, at most `margin_fraction` of the equity is tied up as margin: with the default `0.5` it stops opening once less than half of a venue's equity is free.
2. **Safety stop.** Before each order it reads both venues' margin (cached for 2 seconds). While either venue's maintenance margin is above `max_margin_ratio` of its equity, it opens nothing and says why in `paused`. The same check applies to exits: raise `max_margin_ratio` to exit when margin is tight.

## Source

`tribulnation/strategies/hedged_taker.py`:

```python
"""Hedged taker: take one perp market while its price beats another's by an edge, and hedge each fill on the other at once."""

from datetime import timedelta
from decimal import Decimal
import asyncio

from tribulnation.engine import Process, RestartPolicy

from tribulnation.strategies.hedge import Hedged, HedgedParams


class HedgedTakerParams(HedgedParams):
  """The two markets, the direction, the edge to take at, and the size and margin limits."""

  min_edge_bps: Decimal = Decimal(10)
  """Take only at prices at least this far better than the hedge market's best price, in basis points."""
  every: timedelta = timedelta(seconds=1)
  """Time between looks at the two books."""


class HedgedTaker(Hedged[HedgedTakerParams], name='hedged-taker'):
  """Take `slice` on `market` with an IOC whenever its best price beats `hedge`'s by `min_edge_bps`, until the position reaches `size`; each fill is hedged on `hedge` at once."""

  Params = HedgedTakerParams
  restart = RestartPolicy(on='error', delay=5.0)

  def interval(self) -> float:
    """Seconds between looks, for the loop's timer."""
    return self.params.every.total_seconds()

  @Process.loop(every=interval)
  async def take(self):
    """Send one IOC on `market` if the edge is there and the limits allow it."""
    await self.live.wait()
    book, hedge = await asyncio.gather(
      self.market.depth(levels=1), self.hedge.depth(levels=1)
    )
    ours = book.asks if self.sign > 0 else book.bids
    theirs = hedge.bids if self.sign > 0 else hedge.asks
    if not (ours and theirs):
      return
    limit = self.edge_price(theirs[0].price, self.params.min_edge_bps)
    if (ours[0].price - limit) * self.sign <= 0 and (
      qty := await self.order_qty(limit)
    ):
      await self.ioc(
        self.market, {'qty': self.sign * qty, 'price': limit, 'type': 'MARKET'}
      )
```

`tribulnation/strategies/hedge.py`, shared with [`hedged-maker`](hedged_maker.md):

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

← [DCA](dca.md) · **Next:** [Hedged Maker](hedged_maker.md) →

<!-- /next -->
