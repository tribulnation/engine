"""Tutorial step 7: the same task with a hand-written `run()`, over a stream it holds open."""

from decimal import Decimal
import asyncio

from tribulnation.engine import BaseParams, MarketId, Process, State


class MidParams(BaseParams):
  """What a `mid` task is started with."""

  market: MarketId
  """Market whose order book to stream."""
  every: float = 1.0
  """Seconds between updates."""


class Mid(Process[MidParams]):
  """Stream one market's order book and keep its mid price in a State."""

  mid = State[Decimal | None](None)
  """The latest mid price; `None` until the first book arrives."""

  async def run(self):
    market = await self.sdk.market(self.params.market)
    async with market.depth_stream() as books:
      async for book in books:
        self.mid.set((book.best_bid.price + book.best_ask.price) / 2)
        await asyncio.sleep(self.params.every)
