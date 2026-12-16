"""Metrics sample: a process that declares a counter, a gauge and a histogram."""

import asyncio

from tribulnation.engine import BaseParams, MarketId, Process
from tribulnation.engine.metrics import Bands, Counter, Gauge, Histogram


class WatchParams(BaseParams):
  """What a `watch` task is started with."""

  market: MarketId
  """Market whose order book to read."""


class Watch(Process[WatchParams]):
  """Read one market's order book every second and measure it."""

  books = Counter('count', labels=('market',))
  """Order books read, per market."""
  spread = Gauge('bps', bands=Bands(on='last', warn=20, bad=50))
  """Best ask over best bid."""
  read_time = Histogram('s')
  """Time one order book read takes."""

  async def run(self):
    market = await self.sdk.market(self.params.market)
    while True:
      with self.read_time.time():
        book = await market.depth(levels=1)
      self.books.inc(market=self.params.market)
      self.spread.set(float(book.best_ask.price / book.best_bid.price - 1) * 10_000)
      await asyncio.sleep(1)
