"""Tutorial step 2: publish the mid price as a State."""

from decimal import Decimal

from tribulnation.engine import BaseParams, Process, State


class Mid(Process[BaseParams]):
  """Read one market's order book every second and keep its mid price in a State."""

  mid = State[Decimal | None](None)
  """The latest mid price; `None` until the first book arrives."""

  async def setup(self):
    self.market = await self.sdk.market('sim:perp:BTC')

  @Process.loop(every=1.0)
  async def update(self):
    book = await self.market.depth(levels=1)
    self.mid.set((book.best_bid.price + book.best_ask.price) / 2)
