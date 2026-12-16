# Trading Engine

> Run trading strategies as supervised tasks, with typed dependencies between them, restart policies, per-task logs and a live dashboard.

A **process** is a class you write; a **task** is one running instance of it, keyed by `process/id` (for example `maker/btc`). Tasks declare what they require from each other, and the engine starts, waits for, stops and restarts them accordingly. Venue access goes through the [Tribulnation SDK](https://github.com/tribulnation/sdk) gateway.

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

A process:

```python
from tribulnation.engine import BaseParams, Handle, Process, RestartPolicy, State

from .hedger import Hedger


class MakerParams(BaseParams):
  market: str
  hedger: str = 'btc'


class Maker(Process[MakerParams]):
  restart = RestartPolicy(on='error', delay=5.0)
  quoting = State[bool](False)

  @Handle.require(Hedger, when=Hedger.connected)
  def hedger(self) -> str:
    return self.params.hedger

  async def run(self):
    market = await self.sdk.market(self.params.market)
    position = self.hedger.get(Hedger.position, max_age=60)
    ...
```

Starting `maker/btc` starts `hedger/btc` first, waits until it is `connected`, and ends the Maker's attempt if the Hedger stops holding. Read more in the [Quickstart](docs/quickstart.md).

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
