"""Tutorial step 1: log a market's mid price."""

from tribulnation.engine import BaseParams, Process


class Mid(Process[BaseParams]):
  """Read one market's order book every second and log its mid price."""

  async def setup(self):
    self.market = await self.sdk.market('sim:perp:BTC')

  @Process.loop(every=1.0)
  async def update(self):
    book = await self.market.depth(levels=1)
    mid = (book.best_bid.price + book.best_ask.price) / 2
    self.log.info('mid %s', mid)
