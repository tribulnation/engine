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

# Requirements

One task often needs another: a quoter needs a price. A **requirement** says so in the class, and the engine starts both in the right order.

Create `quote.py`, next to `mid.py`:

```python
"""Tutorial step 4: a second task that reads the first."""

from decimal import Decimal

from tribulnation.engine import BaseParams, Handle, MarketId, Process, State

from mid import Mid, MidParams


class QuoteParams(BaseParams):
  """What a `quote` task is started with."""

  market: MarketId
  """Market to quote."""
  discount: Decimal = Decimal('0.01')
  """How far below the mid to bid, as a fraction (0.01 is 1%)."""


class Quote(Process[QuoteParams]):
  """Follow a market's `mid` task and keep the price to bid in a State."""

  bid = State[Decimal | None](None)
  """The price to bid; `None` until the mid is known."""

  @Handle.require(Mid)
  def source(self) -> tuple[str, MidParams]:
    return self.id, MidParams(market=self.params.market)

  @Process.on(source, Mid.mid)
  async def requote(self, mid: Decimal | None):
    if mid is not None:
      self.bid.set(mid * (1 - self.params.discount))
```

`Quote` computes the price it would bid: 1% under the mid. It never touches the market. It reads the `mid` State of a `mid` task instead.

The requirement names that task:

```python
@Handle.require(Mid)
def source(self) -> tuple[str, MidParams]:
  return self.id, MidParams(market=self.params.market)
```

1. `Handle.require(Mid)` says this process needs a task of `Mid`.
2. The function says which one: the task with the same id, on the same market. So `quote/btc` needs `mid/btc`.

A loop runs on a timer. A **handler** runs each time a value changes, here the `mid` State of that task:

```python
@Process.on(source, Mid.mid)
async def requote(self, mid: Decimal | None):
  if mid is not None:
    self.bid.set(mid * (1 - self.params.discount))
```

It gets the current value first, then the latest after every change. A process can have any number of loops and handlers, and they run side by side.

Now change `engine.sim.toml`. Load both processes, and start only the `quote` task:

```toml
[engine]
processes = ["mid:Mid", "quote:Quote"]

[[tasks]]
process = "quote"
id      = "btc"
args    = { market = "sim:perp:BTC" }

[sim.assets.BTC]
price = "60000"

[sim.assets.ETH]
price = "3000"

[sim.accounts.sim.markets.BTC]
asset = "BTC"

[sim.accounts.sim.markets.ETH]
asset = "ETH"
```

## Run it

```bash
tn engine sim
```

```
09:18:34  tribulnation.engine.runtime               auto-start mid/btc by quote/btc
09:18:34  tribulnation.engine.runtime               start quote/btc by config
```

You asked for `quote/btc`, and the engine started `mid/btc` first, with the params the requirement gave. Open **Processes** in the **⋯** menu at the top right, then its **Requirements** tab. It draws the running tasks:

![The Requirements tab of the Processes page: the task quote/btc, with an arrow labelled "source", outlined in red, down to the task mid/btc.](../media/tutorial/graph.png)

The arrow is the requirement, under the name you gave it.

## Stop the one below

Stop `mid/btc`, from a second terminal or with **Stop** on its page, which first lists every task it will stop:

```bash
tn engine task stop mid btc
```

```
09:18:40  tribulnation.engine.runtime               stop mid/btc by cli
09:18:40  tribulnation.engine.runtime               stop quote/btc by cli (requires mid/btc)
```

`quote/btc` can't run without its price, so it stops too, and the log says why.

The other direction is gentler. Stop only `quote/btc`, and `mid/btc` stays up for 30 seconds in case someone needs it again. Then the engine stops it, because it started it.

## Recap

A requirement names the task a process needs. The engine starts that task first, stops the dependent with it, and draws the graph. A handler runs on each new value.

`self.source` is a **handle**. It can also read on demand, with `self.source.get(Mid.mid)`. All of it is in [Requirements and Handles](../concepts/requirements.md).

<!-- next -->

---

← [Params](params.md) · **Next:** [Restarts and `shutdown()`](restarts.md) →

<!-- /next -->
