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
