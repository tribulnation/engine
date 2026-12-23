"""Spread watch: keep a market's bid-ask spread in States and log it. Places no orders."""

from datetime import timedelta
from decimal import Decimal
import logging
import time

from typing_extensions import Annotated

from tribulnation.engine import (
  BaseParams,
  MarketId,
  Process,
  RestartPolicy,
  State,
  Unit,
)


class SpreadWatchParams(BaseParams):
  """Which market to watch, and when to log."""

  market: MarketId = 'hl::BTC'
  """Market whose order book to stream."""
  wide_bps: Annotated[Decimal, Unit('bps')] = Decimal(10)
  """Log at warning level while the spread is wider than this, in basis points of the mid."""
  log_every: timedelta = timedelta(seconds=10)
  """Time between log lines; the States update on every book."""
  quiet: bool = False
  """Log only spreads wider than `wide_bps`."""


class SpreadWatch(Process[SpreadWatchParams], name='spread-watch'):
  """Stream a market's order book and keep its spread, in price and in basis points."""

  Params = SpreadWatchParams
  restart = RestartPolicy(on='error', delay=5.0)
  spread = State[Decimal | None](None)
  """Best ask minus best bid; `None` while a side of the book is empty."""
  spread_bps = State[Decimal | None](None)
  """The spread in basis points of the mid, to two decimals."""

  async def run(self):
    market = await self.sdk.market(self.params.market)
    logged = float('-inf')
    async with market.depth_stream(levels=1) as books:
      async for book in books:
        if book.bids and book.asks:
          bid, ask = book.bids[0].price, book.asks[0].price
          bps = (ask - bid) / (ask + bid) * 20_000
          self.spread.set(ask - bid)
          self.spread_bps.set(bps.quantize(Decimal('0.01')))
        else:
          self.spread.set(None)
          self.spread_bps.set(None)
        current = self.spread_bps()
        wide = current is not None and current > self.params.wide_bps
        due = time.monotonic() - logged >= self.params.log_every.total_seconds()
        if due and (wide or not self.params.quiet):
          level = logging.WARNING if wide else logging.INFO
          self.log.log(level, 'spread %s (%s bps)', self.spread(), current)
          logged = time.monotonic()
