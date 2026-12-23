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
    """Once the positions read hedged, take with one `MARKET` order at the edge price if the limits allow, then wake the hedger."""
    await self.live.wait()
    if not self.hedged:
      return
    async with self.retried():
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
          held, qty = self.position, self.sign * qty
          # Expect it whole meanwhile, so the hedger can act on a fill before the answer.
          self.position, self.hedged = held + qty, False
          self.position = held + await self.place(self.market, qty=qty, price=price)
          self.hedger.wake()
