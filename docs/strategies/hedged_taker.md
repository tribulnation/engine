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
> The strategy treats its two markets on the account as its own. Don't hold other positions or orders on `market` or `hedge` in that account while it runs: it trades on `hedge` whatever leaves the two positions unmatched, at start and after every fill, and cancels every open order on `market` when it starts and stops.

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
| `paused` | Why it opens no new risk (tight margin, or an order in flight for more than 6 seconds, with what to do); empty while it may |
| `fills` (Stream) | Fills on both markets, with price, signed quantity, maker flag and time |

## How it behaves

1. Every second, while the two positions read as hedged (see [Hedging](#hedging)), it reads both books. Buying, it sends a `MARKET` buy on `market` with a worst price `edge_bps` plus both taker fees under `hedge`'s best bid, if `market`'s best ask is at or under it; selling mirrors this. A `MARKET` order never rests and never fills worse than its price, so every fill keeps the edge.
2. Each order is `order_notional` worth, or all that is left of `max_notional` when the rest would be under `market`'s minimum order, cut to the [margin limits](#margin). `max_notional` is a target position: buying with `max_notional = 5000` stops once the long on `market` is worth 5000. Once nothing is left to take and every fill is hedged, the task stops itself, as `stopped`. The position is read from the venue at start, so a restart, or a new task on the same markets, carries on from what the account holds and never trades `max_notional` twice.
3. The order is confirmed: the call waits up to 5 seconds for its final fill. The take is then in flight until `market`'s position shows that fill (see [Hedging](#hedging)), which is counted toward `max_notional` and wakes the hedger. Until the hedger has read the two positions as hedged, the taker sends no order and reads nothing from the venues.
4. Exits use the same strategy: the other `side`, with `max_notional` the position to stop at. Selling with `max_notional = 0` closes a long; with `max_notional = 2000` it trims it to 2000.

## Hedging

[`hedged-taker`](hedged_taker.md) and [`hedged-maker`](hedged_maker.md) hedge the same way, with the shared module `hedge.py`:

1. **The positions are the target.** The hedger reads both venues' positions and trades on `hedge` whatever leaves them unmatched, with one `MARKET` order at `hedge`'s best price plus `slippage_bps`, confirmed within 5 seconds. Before placing it, it cancels what rests on `market` (the maker's quote; the taker's orders never rest), so the quote does not rest while the hedge is in flight. It runs when the task starts, so a restart hedges what an earlier run left, and on every fill of either market; there is no timer. Fills are never added up into a quantity to hedge: the taker's confirmed orders and the maker's trades stream of `market` only move the position counted toward `max_notional`.
2. **In flight until there is evidence.** A hedge is in flight from placing it until there is evidence of its outcome, and the hedger acts on no other read meanwhile, so a position read that lags a hedge does not get it hedged twice. No timer ends it. A known fill is over once `hedge`'s position has moved by it from the read before the order. A rejected order (`OrderRejected`, the one error the SDK documents as not placed) and a fill of zero are over at once. A fill the venue did not report within the 5 seconds is over once `hedge`'s position has moved the order's way, or the venue reports the order final with no fill. A placement that failed with any other error may have been placed all the same: it is over once `hedge`'s position has moved the order's way. The evidence is read every second, and a read that fails keeps the hedge in flight without restarting the task. The rest of the task starts no read meanwhile: the taker reads no book and no margin, and the maker reads no margin and places no quote. The taker's take is in flight the same way, against `market`'s position. All this relies on position reads that do not go back in time: if one read shows a hedge's fill and a later one, say from an older replica, no longer does, the hedger takes the later read as the position and hedges again, then trades the excess back when a read shows both fills.
3. **In flight for more than 6 seconds.** The order is not sent again and not given up. Six seconds after placing it (the 5 seconds to confirm, and a second for a read of the evidence), whatever it is still waiting for (the venue's answer to the placement, a read, or the position), the task logs one error and says in `paused` which order it is (quantity and market) and what to do: check both positions, then restart the task, which reads the positions afresh. Meanwhile it opens nothing new and does not stop at `max_notional`. If the evidence arrives after all, such as an order that lands late, it clears `paused` and carries on by itself. It stays paused when `hedge`'s position moved the other way while the hedge was in flight, when an order of unknown fill filled nothing on a venue that no longer finds a finished order, and when an order whose placement failed never lands. A take and a hedge can be in flight at once: each is reported on its own, and `paused` shows the one reported first until it is over.
4. **Partial fills.** A hedge that fills part, or nothing, is logged as a warning; a second later the hedger reads the positions again and trades the rest. What is left under `hedge`'s minimum order size counts as hedged and goes out with the next fill.
5. **Hedged.** The hedger calls the two positions hedged only when `market`'s also reads what the fills add up to; until then it reads again every second, so a read that lags a fill on `market` can't leave it unhedged. Nothing new opens on `market` meanwhile. A read still apart from the fills 7 seconds on means a fill was never counted, such as a trade on `market` that was not the task's: the task fails, and restarts from the venue's position. It does not fail while a take is in flight for more than 6 seconds; that take's fill is counted once it is over. `hedge`'s position has no such check. A fill on `hedge` that is not the task's, such as a liquidation, wakes the hedger once; if `hedge`'s position read does not show it yet, the two positions read as hedged. The task then carries on, and may take more or stop at `max_notional`, with that fill unhedged until the next fill on either market or a restart has the positions read again.
6. **Errors and restarts.** Any other error, such as a failed read of the positions or a failed cancel of the quote before a hedge, a failed read of a book or the margin, or a broken trades stream, fails the task, which restarts after 5 seconds and reads both positions afresh. A restart forgets an order in flight. While a hedge is in flight, the task can still fail on a stream that breaks (either trades stream, or the maker's book stream of `hedge`), on a call that was under way when the hedge started, and on the maker's cancel of a quote that landed after the hedger's cancel. If a forgotten hedge lands after the restart's read, or a position read lags it by longer than the restart takes, it is hedged twice; the hedger trades the excess back when it next reads the positions, at the next fill on either market. A forgotten take is read from `market`'s position.
7. **Stops.** Stopping the task cancels every open order on `market`, twice half a second apart for a quote that was on its way. If the two positions don't match then, it logs an error: start the task again to hedge the rest, or trade it by hand. A mismatch under `hedge`'s minimum order size, which no order can hedge, is logged as info instead. A killed engine runs no cleanup, so the next start cancels what is left on `market` and hedges first.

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
    """Once the positions read hedged, take with one `MARKET` order at the edge price if the limits allow, count its fill once `market`'s position shows it and wake the hedger."""
    await self.live.wait()
    if not self.hedged():
      return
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
        filled = await self.place(
          self.market, qty=self.sign * qty, price=price, held=self.position
        )
        if filled:
          self.position += filled
          self.hedger.wake()
```

`tribulnation/strategies/hedge.py`, shared with [`hedged-maker`](hedged_maker.md):

```python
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
```

<!-- next -->

---

← [DCA](dca.md) · **Next:** [Hedged Maker](hedged_maker.md) →

<!-- /next -->
