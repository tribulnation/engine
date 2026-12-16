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
> `dca` buys a fixed amount of a market on a fixed interval, with an IOC limit at the ask plus a slippage allowance, optionally only while the ask is below a cap.

```bash
tn engine task start dca btc -p market=hl::BTC -p amount=100 -p every=P1D -p max_price=120000
```

## Params

| Param | Default | What it is |
| --- | --- | --- |
| `market` | required | Market to buy in |
| `amount` | required | Amount to spend on each buy, in the market's quote currency |
| `every` | `P1D` | Time between buys, an ISO 8601 duration such as `PT6H` (or a number of seconds in TOML) |
| `max_price` | none | Skip a buy while the best ask is above this price; empty buys at any price |
| `slippage` | `0.005` | Worst price accepted, as a fraction above the best ask (`0.005` is 0.5%) |

## States

| State | What it is |
| --- | --- |
| `next_buy` | When the next buy is due (UTC) |
| `bought` | Base quantity bought in this attempt: the fill the venue reports at placement, or the ordered quantity where it reports none |

## How it behaves

1. Each buy is a `MARKET` order, which the SDK sends as an immediate (IOC) limit at the best ask plus `slippage`. It buys `amount` worth at the ask, rounded down to the market's step size; a buy below the minimum order size is skipped with a warning.
2. A buy is skipped, and the next one is due `every` later, when the book has no ask or the ask is above `max_price`.
3. A buy whose order call fails is logged and skipped, not retried: after a network error the order may have gone through, and a missed buy is better than two.
4. On start, it reads the fills of the last `every` from the venue and waits until `every` after the last buy on the account's market, so a crash, restart or redeploy never buys twice in one interval. Any buy on that market counts: manual ones, and those of other processes trading the same account.

## Source

`tribulnation/strategies/dca.py`:

```python
"""Dollar-cost averaging: buy a fixed amount at market on a fixed interval."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import asyncio

from tribulnation.engine import BaseParams, MarketId, Process, RestartPolicy, State
from tribulnation.sdk import Error


class DcaParams(BaseParams):
  """What to buy, how much, how often, and up to what price."""

  market: MarketId
  """Market to buy in."""
  amount: Decimal
  """Amount to spend on each buy, in the market's quote currency."""
  every: timedelta = timedelta(days=1)
  """Time between buys."""
  max_price: Decimal | None = None
  """Skip a buy while the best ask is above this price. Empty: buy at any price."""
  slippage: Decimal = Decimal('0.005')
  """Worst price accepted, as a fraction above the best ask (0.005 is 0.5%)."""


class Dca(Process[DcaParams], name='dca'):
  """Buy `amount` worth of `market` every `every` with an IOC limit at the ask plus `slippage`, skipping while the ask is above `max_price`."""

  Params = DcaParams
  restart = RestartPolicy(on='error', delay=60.0)
  next_buy = State[datetime | None](None)
  """When the next buy is due, in UTC."""
  bought = State[Decimal](Decimal(0))
  """Base quantity bought in this attempt: the fill the venue reports at placement, or the ordered quantity where it reports none."""

  def interval(self) -> float:
    """Seconds between buys, for the loop's timer."""
    return self.params.every.total_seconds()

  async def setup(self):
    self.market = await self.sdk.market(self.params.market)
    self.rules = await self.market.rules()
    # Orders outlive attempts: wait out the interval since the last buy on the account's
    # market (any buy, including manual ones), so a restart never buys twice.
    start = now() - self.params.every
    trades = await self.market.trades_history(start, now()).sync()
    last = max((t.time for t in trades if t.qty > 0 and t.time), default=None)
    self.next_buy.set(last + self.params.every if last else now())

  @Process.loop(every=interval)
  async def buy(self):
    """Place one buy of `amount`, unless there is no ask or it is above `max_price`."""
    if due := self.next_buy():
      await asyncio.sleep(max(0.0, (due - now()).total_seconds()))
    self.next_buy.set(now() + self.params.every)
    book = await self.market.depth(levels=1)
    if not book.asks:
      self.log.warning('skipped: no ask')
      return
    ask = book.best_ask.price
    if self.params.max_price is not None and ask > self.params.max_price:
      self.log.info('skipped: ask %s is above max_price %s', ask, self.params.max_price)
      return
    qty = self.rules.notional2qty(self.params.amount, price=ask)
    if qty is None:
      self.log.warning(
        'skipped: %s is below the minimum order size', self.params.amount
      )
      return
    limit = self.rules.ceil_price(ask * (1 + self.params.slippage))
    try:
      response = await self.market.place_order(
        {'qty': qty, 'price': limit, 'type': 'MARKET'}
      )
    except Error as e:
      # The order may have gone through; a missed buy is better than two.
      self.log.error('buy failed, skipping this one: %s', e)
      return
    filled = response.filled_qty if response.filled_qty is not None else qty
    self.bought.set(self.bought() + filled)
    self.log.info('bought %s at up to %s', filled, limit)


def now() -> datetime:
  """The current time, in UTC."""
  return datetime.now(timezone.utc)
```

<!-- next -->

---

← [Spread Watch](spread_watch.md) · **Next:** [Reference](../reference/index.md) →

<!-- /next -->
