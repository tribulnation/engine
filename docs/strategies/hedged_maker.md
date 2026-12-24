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
> `hedged-maker` enters or exits a funding-arbitrage pair between two perp markets of the same asset as a maker. It rests a post-only quote on one market at a fixed edge against the other's price, and hedges each fill on the other market.

```bash
# Bid for a long on hl::BTC worth 5000 in its quote currency, 10 bps under lighter::BTC's best bid after fees, hedged short on lighter::BTC
tn engine task start hedged-maker btc -p market=hl::BTC -p hedge=lighter::BTC -p side=buy -p max_notional=5000 -p order_notional=500 -p edge_bps=10
```

> [!IMPORTANT]
> The strategy treats its two markets on the account as its own. Don't hold other positions or orders on `market` or `hedge` in that account while it runs: it trades on `hedge` whatever leaves the two positions unmatched, at start and after every fill, and cancels every open order on `market` when it starts and stops.

> [!NOTE]
> Every hedge is placed with `place_order(confirm=)` (SDK 5), so its fill is known or explicitly unknown.

## Params

| Param | Default | What it is |
| --- | --- | --- |
| `market` | required | Market it quotes on |
| `hedge` | required | Market where each fill on `market` is hedged, with `MARKET` orders |
| `side` | required | `buy` or `sell` on `market` |
| `max_notional` | required | Position on `market` to stop at, as notional in `side`'s direction at the current price, in `market`'s quote currency |
| `order_notional` | required | Notional of the quote, in `market`'s quote currency |
| `edge_bps` | `10` | Quote this far better than `hedge`'s best price after fees, in basis points |
| `requote_bps` | `2` | Move the quote once its price is this far from where it should be, in basis points |
| `slippage_bps` | `50` | Worst hedge price, in basis points beyond `hedge`'s best price (`50` is 0.5%) |
| `max_margin_ratio` | `0.5` | Pause while either venue's maintenance margin is above this share of its equity (`1` is liquidation) |

The edge is net of fees: the quote also clears the account's maker fee on `market` and its taker fee on `hedge`, read from both venues when the task starts. Set `edge_bps` to what you want to earn per fill.

## States and Streams

| Member | What it is |
| --- | --- |
| `orders` | The resting quote, if any: id, price, signed quantity |
| `paused` | Why it opens no new risk (tight margin); empty while it may |
| `fills` (Stream) | Fills on both markets, with price, signed quantity, maker flag and time |

## How it behaves

1. On every book of `hedge` it works out the quote: buying, `edge_bps` plus both fees under `hedge`'s best bid, rounded down to the tick; selling, as far over its best ask, rounded up. A quote already resting within `requote_bps` of that price stays; otherwise it is cancelled and placed again, post-only. A post-only quote that would cross `market`'s book is refused by the venue and tried again on the next book.
2. The quote is `order_notional` worth, or all that is left of `max_notional` when the rest would be under `market`'s minimum order, cut to the [margin limits](hedged_taker.md#margin), which are the same as `hedged-taker`'s. `max_notional` is a target position, read from the venue at start and then moved by each fill, so a restart carries on from what the account holds; the other `side` with a lower `max_notional` exits. Once nothing is left to quote and every fill is hedged, the task stops itself, as `stopped`, and the stop cancels the quote.
3. Each fill of the quote, from the trades stream of `market`, is hedged on `hedge` as described in [Hedging](hedged_taker.md#hedging). The hedger cancels the quote before it hedges, so none rests while the positions are unmatched, also when `hedge`'s books have stopped coming. Until the two positions read as hedged again, the maker places no quote and reads nothing from the venues; on each book it only cancels a quote that was on its way when the hedger cancelled. The first book after that places a new quote; `orders` follows. Before placing a new quote it reads the position from the venue, and waits while a fill has not yet come through the trades stream, so a late fill is never quoted over.
4. Starting and stopping the task cancel every open order on `market` (see [Hedging](hedged_taker.md#hedging)).

## Source

`tribulnation/strategies/hedged_maker.py`:

```python
"""Hedged maker: quote one perp market at a fixed edge against another's price, and hedge each fill on the other."""

from decimal import Decimal

from typing_extensions import Annotated

from tribulnation.engine import Process, RestartPolicy, State, Unit
from tribulnation.sdk import OrderRejected
from tribulnation.sdk.market import Book, OrderState

from tribulnation.strategies.hedge import BPS, Hedged, HedgedParams


class HedgedMakerParams(HedgedParams):
  """The two markets, the direction, the edge to quote at, and the size and margin limits."""

  requote_bps: Annotated[Decimal, Unit('bps')] = Decimal(2)
  """Move the quote once its price is this far from where it should be, in basis points."""


class HedgedMaker(Hedged[HedgedMakerParams], name='hedged-maker'):
  """Rest a post-only quote of `order_notional` on `market`, `edge_bps` better than `hedge`'s best price after fees, until the position reaches `max_notional`; each fill is hedged on `hedge`, and the task stops once all is hedged."""

  Params = HedgedMakerParams
  maker = True
  restart = RestartPolicy(on='error', delay=5.0)
  orders = State[tuple[OrderState, ...]](())
  """The resting quote, if any."""
  quoted_at: Decimal | None = None
  """Position on `market` when the quote was placed; any fill replaces the quote."""

  def on_fill(self, qty: Decimal):
    """Count the fill."""
    self.position += qty
    self.hedged = False

  @Process.loop(every=1.0)
  async def quote(self):
    """Requote on every book of `hedge`."""
    await self.live.wait()
    async with self.retried(), self.hedge.depth_stream(levels=1) as books:
      async for book in books:
        await self.requote(book)

  async def requote(self, book: Book):
    """Keep the quote while nothing filled and its price is within `requote_bps`; else cancel it and quote again while the limits allow. No quote and no read until the positions read hedged."""
    if not self.hedged or not self.live.is_set():
      return await self.cancel()
    best = book.bids if self.sign > 0 else book.asks
    price = self.edge_price(best[0].price) if best else None
    if price:
      await self.finish_at_cap(price)
    qty = await self.order_qty(price) if price else None
    kept = self.orders() and self.position == self.quoted_at
    if price and qty and kept:
      if abs(self.orders()[0].price - price) * BPS <= price * self.params.requote_bps:
        return
    await self.cancel()
    if price and qty:
      # Quote again only once every fill of the old quote has come through the trades stream.
      held = await self.market.position()
      if held.size == self.position and (qty := await self.order_qty(price)):
        await self.place_quote(price=price, qty=self.sign * qty)

  async def place_quote(self, *, price: Decimal, qty: Decimal):
    """Place a post-only quote of signed `qty` at `price` and publish it in `orders`."""
    position = self.position
    try:
      response = await self.market.place_order(
        {'qty': qty, 'price': price, 'type': 'POST_ONLY'}
      )
    except OrderRejected as e:
      self.log.debug('quote at %s rejected: %s', price, e)
    else:
      quote = OrderState(
        id=response.id, price=price, qty=qty, filled_qty=Decimal(0), active=True
      )
      self.orders.set((quote,))
      self.quoted_at = position

  async def cancel(self):
    """Cancel the resting quote, if any."""
    if self.orders():
      await self.market.cancel_open_orders()
      self.orders.set(())
```

The shared base `tribulnation/strategies/hedge.py` is listed under [Hedged Taker](hedged_taker.md#source).

<!-- next -->

---

← [Hedged Taker](hedged_taker.md) · **Next:** [Reference](../reference/index.md) →

<!-- /next -->
