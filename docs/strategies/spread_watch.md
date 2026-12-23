<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><a href="../tutorial/index.md">Tutorial</a></td>
<td align="center"><a href="../concepts/index.md">Concepts</a></td>
<td align="center"><b>Strategies</b></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><a href="../internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# Spread Watch

> [!NOTE]
> <!-- tldr -->
> `spread-watch` streams a market's order book, keeps its bid-ask spread in two States and logs it. It places no orders.

```bash
tn engine task start spread-watch btc -p market=hl::BTC -p wide_bps=5 -p log_every=PT30S
```

## Params

| Param | Default | What it is |
| --- | --- | --- |
| `market` | `hl::BTC` | Market whose order book to stream |
| `wide_bps` | `10` | Log at warning level while the spread is wider than this, in basis points of the mid |
| `log_every` | `PT10S` | Time between log lines, an ISO 8601 duration such as `PT1M` (or a number of seconds in TOML); the States update on every book |
| `quiet` | `false` | Log only spreads wider than `wide_bps` |

## States

| State | What it is |
| --- | --- |
| `spread` | Best ask minus best bid; `None` while a side of the book is empty |
| `spread_bps` | The spread in basis points of the mid, to two decimals |

Other processes can read them through a requirement, for example to quote only while the market is tight:

```python
@Handle.require(SpreadWatch, reads=(SpreadWatch.spread_bps,))
def watch(self) -> str:
  return 'btc'
```

## Source

`tribulnation/strategies/spread_watch.py`:

```python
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
```

<!-- next -->

---

← [Strategies](index.md) · **Next:** [DCA](dca.md) →

<!-- /next -->
