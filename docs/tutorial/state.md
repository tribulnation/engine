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

# State

A log line scrolls away. A **State** is a value the task keeps current, and the dashboard shows it live.

Change `mid.py`:

```python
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
```

The State is declared on the class, with its type and its starting value:

```python
mid = State[Decimal | None](None)
```

The loop now writes it, where it used to log:

```python
self.mid.set((book.best_bid.price + book.best_ask.price) / 2)
```

`self.mid()` reads it back.

## Run it

Stop the simulator with Ctrl-C and start it again:

```bash
tn engine sim
```

The terminal is quieter, because the log line is gone. Open `mid/btc` and click its new **State** tab. The value changes as the task sets it:

![The page of the task mid/btc on its State tab. Its one State is outlined in red: mid, its value, and when it was set, just now.](../media/tutorial/state.png)

## Move the market

Click **SIM** at the top right. It opens the Simulator page, which controls the simulated venue. Its **Markets** tab has the prices:

![The Markets tab of the Simulator page: BTC with its price and the buttons from -1% to +1% outlined in red, above its market, sim:perp:BTC, with its mid, spread and position.](../media/tutorial/sim-tab.png)

Click **+1%**, one of the marked buttons, and go back to the task's **State**: `mid` has followed.

## Recap

Declare a State on the class, write it with `.set()`, read it with `()`. The dashboard shows every State of every task.

States are also how tasks read each other, in [Requirements](requirements.md). The fine print is in [Processes](../concepts/processes.md#members).

<!-- next -->

---

← [First process](first-process.md) · **Next:** [Params](params.md) →

<!-- /next -->
