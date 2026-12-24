<!-- github-only -->
<table><tr>
<td align="center"><b>Docs</b></td>
<td align="center"><a href="tutorial/index.md">Tutorial</a></td>
<td align="center"><a href="concepts/index.md">Concepts</a></td>
<td align="center"><a href="strategies/index.md">Strategies</a></td>
<td align="center"><a href="reference/index.md">Reference</a></td>
<td align="center"><a href="internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# Trading Engine

> Run trading strategies as supervised tasks, with restarts, per-task logs and a live dashboard.

You write a strategy as a Python class. The engine runs it, restarts it when it fails, keeps its log and shows its values live. It is for people who run several strategies on crypto venues and are done with scripts in terminal tabs.

```python
from decimal import Decimal

from tribulnation.engine import BaseParams, MarketId, Process, RestartPolicy, State


class MidParams(BaseParams):
  market: MarketId = 'hl::BTC'


class Mid(Process[MidParams]):
  restart = RestartPolicy(on='error', delay=5.0)
  mid = State[Decimal | None](None)

  async def run(self):
    market = await self.sdk.market(self.params.market)
    async with market.depth_stream() as books:
      async for book in books:
        self.mid.set((book.best_bid.price + book.best_ask.price) / 2)
```

Start it once per market, and each task gets its own page (1), live values (2) and log. Here is the [tutorial](tutorial/index.md)'s version, on the simulator:

![The page of the task mid/btc on the dashboard, on its State tab: its name and how long it has been running, marked 1, and its mid State with the current value, marked 2.](media/tutorial/dashboard.png)

## What you get

1. **Supervision**: every task is restarted by its own policy and cleaned up after each run.
2. **Dependencies**: a task declares the tasks it needs, and the engine starts and stops them in order.
3. **One control plane**: the dashboard, the CLI and the HTTP API do the same things, and every action is logged.
4. **A simulator**: rehearse on a simulated venue, with no keys and no money.

Venues are reached through the [Tribulnation SDK](https://github.com/tribulnation/sdk). The engine holds no trading model: what a strategy trades is up to its code.

## Where to go next

1. [Tutorial](tutorial/index.md): build a process step by step on the simulator. Start here.
2. [Quickstart](quickstart.md): install, scaffold a project and connect to a real venue.
3. [Strategies](strategies/index.md): ready-made processes with their full source.
4. [Reference](reference/index.md): the CLI, configuration, the HTTP API and the Python API.

[Concepts](concepts/index.md) explains each part in depth, and [Internals](internals/index.md) is for contributors.

<!-- next -->

---

**Next:** [Quickstart](quickstart.md) →

<!-- /next -->
