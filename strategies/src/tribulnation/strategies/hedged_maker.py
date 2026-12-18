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
