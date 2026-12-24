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

# First process

A **process** is a class that tells the engine what to run. Here is one that logs the mid price of a market every second.

Create `mid.py`:

```python
"""Tutorial step 1: log a market's mid price."""

from tribulnation.engine import BaseParams, Process


class Mid(Process[BaseParams]):
  """Read one market's order book every second and log its mid price."""

  async def setup(self):
    self.market = await self.sdk.market('sim:perp:BTC')

  @Process.loop(every=1.0)
  async def update(self):
    book = await self.market.depth(levels=1)
    mid = (book.best_bid.price + book.best_ask.price) / 2
    self.log.info('mid %s', mid)
```

Then tell the engine about it. Create `engine.sim.toml` next to it:

```toml
[engine]
processes = ["mid:Mid"]

[[tasks]]
process = "mid"
id      = "btc"

[sim.assets.BTC]
price = "60000"

[sim.accounts.sim.markets.BTC]
asset = "BTC"
```

## Run it

```bash
tn engine sim
```

```
13:22:49  tribulnation.engine.runtime               start mid/btc by config
Sim manager  http://localhost:3121  db=engine.sim.db  markets=sim:perp:BTC
sim panel: http://localhost:3121/sim
INFO:     Started server process [4156171]
13:22:50  mid.Mid                                   mid 60004.85
INFO:     Uvicorn running on http://localhost:3121 (Press CTRL+C to quit)
13:22:51  mid.Mid                                   mid 59992.65
13:22:52  mid.Mid                                   mid 60010.65
```

Open http://localhost:3121 and click `mid/btc`. Your task is running (1), and its log is below, newest line first (2):

![The page of the task mid/btc: its name and how long it has been running, marked 1, and its log, marked 2, with one "mid" line per second.](../media/tutorial/first-process.png)

Stop everything with Ctrl-C.

## What you wrote

In `mid.py`:

1. `class Mid(Process[BaseParams])` makes a process. Its name is the class name in lowercase: `mid`.
2. `setup()` runs once when a task starts. It fetches the market and keeps it on `self`.
3. `update()` is a **loop**. `@Process.loop(every=1.0)` asks the engine to run it at the start, then again 1 second after each run ends. Runs of one loop never overlap.
4. `self.sdk` is the connection to the venue. On the simulator it is a simulated venue; later it will be a real one, with the same code.
5. `depth(levels=1)` reads the order book's best bid and best ask.
6. `self.log` writes to the task's own log.

You wrote no `while` and no `sleep()`: the engine keeps the time. If `setup()` or a loop raises, the task fails.

In `engine.sim.toml`:

1. `processes` lists what to load, as `file:Class`.
2. `[[tasks]]` starts one **task**: a running copy of a process. This one is `mid/btc`.
3. The `[sim]` tables create the market `sim:perp:BTC`, starting at 60000.

## Recap

A process is a class, a task is a running copy of it, and a loop is a method the engine repeats. `tn engine sim` runs your tasks on a simulated venue with the real dashboard.

Every `[sim]` setting is in [Rehearsing on the simulator](../reference/cli.md#rehearsing-on-the-simulator), and the rules of loops are in [Loops and handlers](../concepts/processes.md#loops-and-handlers).

<!-- next -->

---

← [Tutorial](index.md) · **Next:** [State](state.md) →

<!-- /next -->
