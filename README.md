# Tribulnation Engine

[![PyPI](https://img.shields.io/pypi/v/tribulnation-engine.svg)](https://pypi.org/project/tribulnation-engine/)
[![Python](https://img.shields.io/badge/python-%3E%3D3.12-blue)](https://pypi.org/project/tribulnation-engine/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/tribulnation/engine/blob/main/LICENSE)
[![Check](https://github.com/tribulnation/engine/actions/workflows/check.yml/badge.svg)](https://github.com/tribulnation/engine/actions/workflows/check.yml)

Write a trading strategy as a small Python class, rehearse it on a simulator, then run it live across exchanges, with a dashboard.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/tribulnation/engine/main/docs/media/readme/dashboard-dark.png">
  <img alt="The engine's dashboard on the simulator: the page of the running task quote/btc, with its Restart and Stop buttons, its Logs, Params and State tabs, and a log of the bids it places" src="https://raw.githubusercontent.com/tribulnation/engine/main/docs/media/readme/dashboard-light.png">
</picture>

## Why use it

- **🧩 Strategies are small classes.** Params are a Pydantic model, State shows live on the dashboard, and the engine schedules your loops and handlers. The built-in DCA strategy is under 90 lines.
- **🧪 Rehearse before you risk money.** `tn engine sim` runs the same code against a simulated venue, with scheduled faults: rejected orders, outages, price jumps.
- **🔁 Supervised, not babysat.** Restart policies, clean shutdown hooks, and dependencies between tasks: the engine starts what a task needs and stops it when nothing does.
- **📊 A live dashboard.** Each task's State, metrics and log, split by run, plus a form to start and edit tasks that lists the markets to pick from.
- **🌐 20 venues through the Tribulnation SDK.** Moving a strategy to another exchange means changing its market ID.
- **📦 Built-in strategies.** `pip install 'tribulnation-engine[strategies]'` adds DCA and a spread watcher, each short enough to read in one go.

## Install

```bash
pip install tribulnation-engine
pip install "tribulnation-engine[strategies]"   # optional: the built-in strategies
```

Python 3.12 or later. The `tn` launcher comes with it: the engine's commands are under `tn engine`.

## Quick Start

```bash
tn engine init            # engine.toml, .env and processes/depth_listener.py
tn engine check           # validate tasks without running anything
tn engine start -v        # gateway + manager, dashboard on http://localhost:3121
tn engine task start depth-listener btc -p market=hl::BTC
```

A process that reads a market's order book every second and logs its mid price. The [tutorial](docs/tutorial/index.md) builds it up step by step:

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

## Documentation

- [Overview](docs/index.md): what the engine does
- [Quickstart](docs/quickstart.md): install, scaffold a project, run and write a process
- [Concepts](docs/concepts/index.md): [processes](docs/concepts/processes.md), [requirements and handles](docs/concepts/requirements.md), [supervision](docs/concepts/supervision.md), [gateway and workers](docs/concepts/workers.md), [stacks](docs/concepts/stacks.md), [metrics](docs/concepts/metrics.md)
- [Strategies](docs/strategies/index.md): the built-in strategies (`tribulnation-strategies`, in [`strategies/`](strategies/README.md)), each with its full source
- [Reference](docs/reference/index.md): [CLI](docs/reference/cli.md), [configuration](docs/reference/configuration.md), [HTTP API](docs/reference/http-api.md), [Python API](docs/reference/python.md), [upgrading](docs/reference/upgrading.md)
- [Internals](docs/internals/index.md): how the engine works inside, development and releases

Where the docs and the code disagree, the code wins.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem, see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
