"""Tutorial step 3: choose the market and the pace with params."""

from decimal import Decimal

from tribulnation.engine import BaseParams, MarketId, Process, State


class MidParams(BaseParams):
  """What a `mid` task is started with."""

  market: MarketId
  """Market whose order book to read."""
  every: float = 1.0
  """Seconds between updates."""


class Mid(Process[MidParams]):
  """Read one market's order book on a timer and keep its mid price in a State."""

  mid = State[Decimal | None](None)
  """The latest mid price; `None` until the first book arrives."""

  async def setup(self):
    self.market = await self.sdk.market(self.params.market)

  def pace(self) -> float:
    return self.params.every

  @Process.loop(every=pace)
  async def update(self):
    book = await self.market.depth(levels=1)
    self.mid.set((book.best_bid.price + book.best_ask.price) / 2)
