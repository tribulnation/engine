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

# Quickstart

## Install

```bash
pip install tribulnation-engine
pip install "tribulnation-engine[uvloop]"   # optional, for [daemon] loop = "uvloop"
pip install "tribulnation-engine[strategies]"   # optional, the built-in strategies
```

The engine needs Python 3.12 or later. It installs the [Tribulnation SDK](https://github.com/tribulnation/sdk), which contains the gateway, and the `tn` launcher, under which the engine's commands are `tn engine ...`. `tn` only finds commands installed in its own Python environment: use the `tn` of the engine's environment (for example `.venv/bin/tn`), or install both globally with `uv tool install tribulnation-cli --with tribulnation-engine`.

## Scaffold a project

```bash
tn engine init
```

This writes three things into the current directory:

- `engine.toml`: the processes to load, the daemon settings, and an account per supported venue, all `public = true` (market data only).
- `.env`: commented-out credential variables. Account values that start with `$` are read from the environment, and `tn engine start` loads `.env` from the directory of `engine.toml`.
- `processes/depth_listener.py`: an example process that streams an order book and logs the top of book.

With `tribulnation-engine[strategies]` installed, `processes` also lists the [built-in strategies](strategies/index.md), one per line after the example's entry; delete a line to drop one.

To trade on a venue, set its account to `public = false`, uncomment its credentials in `engine.toml` and fill them in `.env`.

## Start the engine

```bash
tn engine start -v
```

This starts the SDK gateway, then the manager, which serves the dashboard at http://localhost:3121. `-v` prints the gateway's and the manager's own logs; each task's log is in the dashboard. In another terminal, start a task of the example process:

```bash
tn engine task start depth-listener btc -p market=hl::BTC
tn engine task list      # prints JSON
```

In the dashboard, click the task: its page has its log under **Logs** and its `connected` State under **State**. Stop the task, then stop the engine with Ctrl-C in its terminal (or `tn engine stop` if you started it with `-d`):

```bash
tn engine task stop depth-listener btc
```

## Write a process

Add a file under `processes/` and list its class in `engine.toml`:

```python
# processes/spread.py
from tribulnation.engine import BaseParams, MarketId, Process, RestartPolicy, State


class SpreadParams(BaseParams):
  market: MarketId = 'hl::BTC'


class Spread(Process[SpreadParams]):
  """Publishes the spread of one market."""

  restart = RestartPolicy(on='error', delay=5.0)
  spread = State[float](0.0)

  async def run(self):
    market = await self.sdk.market(self.params.market)
    async with market.depth_stream(queue_size=1, overflow='latest') as books:
      async for book in books:
        if book.bids and book.asks:
          self.spread.set(float(book.asks[0].price - book.bids[0].price))
```

```toml
[engine]
processes = ["processes.depth_listener:DepthListener", "processes.spread:Spread"]
```

The process name defaults to the lowercased class name, `spread`. Restart the engine, or load the class into the running manager with `tn engine register processes.spread:Spread`, then start a task, from the terminal or with **Start task** in the dashboard, whose form is generated from the params model:

```bash
tn engine task start spread btc -p market=hl::BTC
```

Its `spread` State appears on the task's page, and under `states` in `tn engine task get spread btc`.

To start tasks with the engine, list them in `engine.toml`:

```toml
[[tasks]]
process = "spread"
id      = "btc"
args    = { market = "hl::BTC" }
```

## Check and rehearse

Run `tn engine check` before `tn engine start`. It imports every configured process and validates every `[[tasks]]` entry against its params model without running anything, and exits 1 on an error.

To try a process with no money at stake, `tn engine sim` serves the same manager and dashboard over a simulated venue; see [Rehearsing on the simulator](reference/cli.md#rehearsing-on-the-simulator).

Next, [Processes](concepts/processes.md) explains what a process can declare.

<!-- next -->

---

← [Trading Engine](index.md) · **Next:** [Tutorial](tutorial/index.md) →

<!-- /next -->
