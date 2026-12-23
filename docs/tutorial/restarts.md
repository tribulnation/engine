<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><b>Tutorial</b></td>
<td align="center"><a href="../concepts/index.md">Concepts</a></td>
<td align="center"><a href="../strategies/index.md">Strategies</a></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><a href="../internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# Restarts and `shutdown()`

So far a task that fails stays failed, and nothing it did needs undoing. Let `Quote` place its bid, and both start to matter.

Change `quote.py`:

```python
"""Tutorial step 5: rest a real bid, restart after an error and cancel on the way out."""

from decimal import Decimal

from tribulnation.engine import (
  BaseParams,
  Handle,
  MarketId,
  Process,
  RestartPolicy,
  State,
  StopReason,
)

from mid import Mid, MidParams


class QuoteParams(BaseParams):
  """What a `quote` task is started with."""

  market: MarketId
  """Market to bid in."""
  discount: Decimal = Decimal('0.01')
  """How far below the mid to bid, as a fraction (0.01 is 1%)."""
  qty: Decimal = Decimal('0.01')
  """Size of the bid, in the market's base asset."""


class Quote(Process[QuoteParams]):
  """Keep one bid resting below the mid of a market."""

  restart = RestartPolicy(on='error', delay=2.0)
  bid = State[Decimal | None](None)
  """The price of the resting bid; `None` while there is none."""

  @Handle.require(Mid)
  def source(self) -> tuple[str, MidParams]:
    return self.id, MidParams(market=self.params.market)

  async def setup(self):
    self.market = await self.sdk.market(self.params.market)
    self.rules = await self.market.rules()
    await self.market.cancel_open_orders()

  @Process.on(source, Mid.mid)
  async def requote(self, mid: Decimal | None):
    if mid is None:
      return
    price = self.rules.trunc_price(mid * (1 - self.params.discount))
    await self.market.cancel_open_orders()
    await self.market.place_order(
      {'qty': self.params.qty, 'price': price, 'type': 'POST_ONLY'}
    )
    self.bid.set(price)
    self.log.info('bid %s at %s', self.params.qty, price)

  async def shutdown(self, reason: StopReason):
    market = await self.sdk.market(self.params.market)
    await market.cancel_open_orders()
    self.log.info('cancelled the bid (%s)', reason)
```

Three things are new.

**It trades.** `Quote` gets a `setup()` of its own, which fetches the market and its rules. `requote()` now cancels the old bid and places a new one, at a price cut to the market's tick. A `POST_ONLY` order rests in the book and never takes.

**It restarts.** One line sets the policy:

```python
restart = RestartPolicy(on='error', delay=2.0)
```

When a run fails, the engine waits 2 seconds and starts a new **attempt**: a fresh instance of the class, with fresh States. Without this line, a failed task stays down.

**It cleans up.** The engine calls `shutdown()` after every attempt whose `setup()` returned, whatever ended it:

```python
async def shutdown(self, reason: StopReason):
  market = await self.sdk.market(self.params.market)
  await market.cancel_open_orders()
  self.log.info('cancelled the bid (%s)', reason)
```

`setup()` cancels too, but places nothing: if it fails, no `shutdown()` runs for that attempt. If the engine itself is killed, no `shutdown()` runs and the bid stays in the book, so each attempt starts by clearing what the last one may have left.

## Run it

```bash
tn engine sim
```

```
09:20:28  tribulnation.engine.runtime               auto-start mid/btc by quote/btc
09:20:28  tribulnation.engine.runtime               start quote/btc by config
09:20:28  quote.Quote                               bid 0.01 at 59376.9
09:20:29  quote.Quote                               bid 0.01 at 59372.3
```

## Break it

Click **SIM**, then the **Faults** tab. Under **Switch on**, click the `reject` cell of `sim:perp:BTC`:

![The Faults tab of the Simulator page: the reject fault set on sim:perp:BTC, for 50 % of calls, and under "Switch on" a grid of ready-made faults per account and market. The reject cell of sim:perp:BTC is on and outlined in red.](../media/tutorial/reject.png)

The simulated venue now refuses half of the orders. Watch the terminal until one fails:

```
09:20:34  tribulnation.engine.runtime.supervisor    run failed
Traceback (most recent call last):
  ...
tribulnation.sdk.core.exc.OrderRejected: OrderRejected(sim: rejected)
09:20:34  quote.Quote                               cancelled the bid (error)
09:20:36  quote.Quote                               bid 0.01 at 59418.2
```

The run failed, `shutdown('error')` cancelled the bid, and 2 seconds later a new attempt was quoting again. Click the cell again to switch the fault off.

Open `quote/btc` from **Tasks**. Until the new attempt has run for a minute, its page says which try it is on (1) and shows the last error. Its log has a heading per attempt, the newest open (2):

![The page of the task quote/btc. Marked 1, under its name: how long it has been running and which try it is on. Below it, the last error, OrderRejected, with its traceback folded. Marked 2, the log: the newest run open, with its bids, above the earlier runs, each marked failed and folded.](../media/tutorial/runs.png)

Click an earlier run to see its lines, the error and its traceback among them.

## Stop it

Stop `quote/btc` with its **Stop** button, or from a second terminal:

```bash
tn engine task stop quote btc
```

```
09:20:39  tribulnation.engine.runtime               stop quote/btc by cli
09:20:39  quote.Quote                               cancelled the bid (requested)
```

The reason tells `shutdown()` why it runs: `requested` for a stop, `error` for a failure, `dependency` when a required task went away, and `shutdown` when the engine itself stops, as on Ctrl-C.

## Recap

`restart` decides whether a failed task comes back. `shutdown()` runs after every attempt whose `setup()` returned, so cleanup has one place. A restart clears the task's memory, not the venue, so `setup()` checks what is already there.

Delays that grow, restart budgets and every status are in [Supervision](../concepts/supervision.md).

<!-- next -->

---

← [Requirements](requirements.md) · **Next:** [Rehearse with faults](faults.md) →

<!-- /next -->
