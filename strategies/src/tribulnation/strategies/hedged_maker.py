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
