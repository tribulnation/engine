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

# DCA

> [!NOTE]
> <!-- tldr -->
> `dca` buys a fixed notional of a market on fixed clock slots, never above `max_price`, until it has spent `total_notional`.

```bash
# Buy 100 of BTC (in hl::BTC's quote currency) every day at 00:00 UTC, up to 3000 in all, never above 120000
tn engine task start dca btc -p market=hl::BTC -p order_notional=100 -p total_notional=3000 -p interval=P1D -p max_price=120000
```

## Params

| Param | What it is |
| --- | --- |
| `market` | Market to buy in |
| `order_notional` | Notional of each buy, in `market`'s quote currency |
| `total_notional` | Notional to buy in all, in `market`'s quote currency |
| `interval` | Time between buys, an ISO 8601 duration such as `PT6H` (or a number of seconds in TOML) |
| `max_price` | Never pay more than this |

## States

| State | What it is |
| --- | --- |
| `spent` | Quote spent so far: each buy's reported fill (or the ordered quantity where the venue reports none) at the ask it was sized from |

## How it behaves

1. Buys happen on clock slots: multiples of `interval` since 1970-01-01 UTC, so `P1D` buys at 00:00 UTC and `PT6H` at 00:00, 06:00, 12:00 and 18:00 UTC. The first buy is at the next slot after the task starts.
2. Each buy sizes `order_notional` at the best ask, rounded down to the market's step size, and sends it as a `MARKET` order capped at `max_price`. It waits up to 5 seconds for the venue to confirm the fill. A notional below the market's minimum order size places nothing.
3. It stops once one more buy would take `spent` past `total_notional`.
4. An error restarts the task after a minute, and it waits for the next slot: a slot is bought at most once. `spent` is a [durable State](../concepts/processes.md#durable-states): it survives restarts of the task and of the engine, and a restart with new params, so `total_notional` counts every buy until the task is purged.

## Source

`tribulnation/strategies/dca.py`:

```python
"""Dollar-cost averaging: buy a fixed notional on fixed clock slots, up to a total."""

from datetime import timedelta
from decimal import Decimal
import asyncio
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
from tribulnation.sdk.market import Order


class DcaParams(BaseParams):
  """What to buy, how much, how often, and up to what price."""

  market: MarketId
  order_notional: Annotated[Decimal, Unit(quote='market')]
  """Notional of each buy, in `market`'s quote currency."""
  total_notional: Annotated[Decimal, Unit(quote='market')]
  """Notional to buy in all, in `market`'s quote currency."""
  interval: timedelta
  """Time between buys, on its multiples since 1970-01-01 UTC (daily: 00:00 UTC)."""
  max_price: Annotated[Decimal, Unit(quote='market')]
  """Never pay more than this."""


class Dca(Process[DcaParams], name='dca'):
  """Buy `order_notional` of `market` every `interval`, at most at `max_price`, until `total_notional` is spent.

  An error restarts the task, which waits for the next slot: a slot is bought at most once.
  """

  Params = DcaParams
  restart = RestartPolicy(on='error', delay=60.0)
  spent = State[Decimal](Decimal(0), durable=True)
  """Quote spent, at the ask of each buy. Kept across restarts until the task is purged."""

  async def run(self):
    p = self.params
    market = await self.sdk.market(p.market)
    rules = await market.rules()
    period = p.interval.total_seconds()
    while self.spent() + p.order_notional <= p.total_notional:
      await asyncio.sleep(period - time.time() % period)
      ask = (await market.depth(levels=1)).best_ask.price
      if (qty := rules.notional2qty(p.order_notional, price=ask)) is not None:
        order: Order = {'qty': qty, 'price': p.max_price, 'type': 'MARKET'}
        response = await self.sdk.place_order(
          p.market, order, confirm=timedelta(seconds=5)
        )
        filled = qty if response.filled_qty is None else response.filled_qty
        self.spent.set(self.spent() + filled * ask)
```

<!-- next -->

---

← [Spread Watch](spread_watch.md) · **Next:** [Hedged Taker](hedged_taker.md) →

<!-- /next -->
