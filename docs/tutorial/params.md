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

# Params

The market is fixed in the code. **Params** make it a choice, so one process can run as many tasks.

Change `mid.py`:

```python
"""Tutorial step 3: choose the market and the pace with params."""

from decimal import Decimal

from tribulnation.engine import BaseParams, MarketId, Process, State


class MidParams(BaseParams):
  """What a `mid` task is started with."""

  market: MarketId
  """Market whose order book to read."""
  every: float = 1.0
  """Seconds between updates."""


class Mid(Process[MidParams]):
  """Read one market's order book on a timer and keep its mid price in a State."""

  mid = State[Decimal | None](None)
  """The latest mid price; `None` until the first book arrives."""

  async def setup(self):
    self.market = await self.sdk.market(self.params.market)

  def pace(self) -> float:
    return self.params.every

  @Process.loop(every=pace)
  async def update(self):
    book = await self.market.depth(levels=1)
    self.mid.set((book.best_bid.price + book.best_ask.price) / 2)
```

Params are a class of typed fields:

```python
class MidParams(BaseParams):
  """What a `mid` task is started with."""

  market: MarketId
  """Market whose order book to read."""
  every: float = 1.0
  """Seconds between updates."""
```

`market` has no default, so every task must give one. `every` is optional. The process names its params class in `Process[MidParams]` and reads the values as `self.params`.

The loop's pace is now a param too. A decorator is read before any task exists, so it can't hold `self.params.every`. It names a method instead, and the engine asks that method for the seconds:

```python
def pace(self) -> float:
  return self.params.every

@Process.loop(every=pace)
async def update(self):
```

The `btc` task now needs a market. Change `engine.sim.toml`, and add a second market while you are there:

```toml
[engine]
processes = ["mid:Mid"]

[[tasks]]
process = "mid"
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

## Start a task from the dashboard

Restart the simulator, open the dashboard and click **Start task**. Choose `Mid` and name the task `eth`.

`market` is a `MarketId`, not a plain `str`. That type is what turns the field into a market picker. Click **Browse**: it lists the simulator's markets, with names and icons from the [market catalogue](https://catalogue.tribulnation.com/). On a real venue it lists that venue's markets the same way.

![The Start task form for Mid with the market picker open and outlined in red: Simulator, Perpetuals, then the markets BTC/USDC and ETH/USDC with their icons.](../media/tutorial/market-picker.png)

Choose **ETH/USDC**. The field now holds `sim:perp:ETH` (1). Open the optional settings and set `every` to 5 (2):

![The Start task form: Task ID "eth", then Market "sim:perp:ETH" named as Simulator, ETH/USDC, perp, marked 1, and Every "5" with its description, marked 2.](../media/tutorial/start-form.png)

The whole form is built from `MidParams`: a field per param, required ones first, each docstring as help text. Click **Start**.

![Two running tasks, mid/btc and mid/eth. The selected mid/eth shows its params outlined in red, market=sim:perp:ETH every=5.](../media/tutorial/params.png)

> [!NOTE]
> The picker over the simulator's markets needs an engine release newer than 0.14.0.

The terminal does the same:

```bash
tn engine task start mid eth -p market=sim:perp:ETH -p every=5
```

It can ask for the State, too:

```bash
tn engine task get mid eth
```

```json
{
  "process": "mid",
  "id": "eth",
  "status": "running",
  "params": {
    "market": "sim:perp:ETH",
    "every": 5.0
  },
  "states": {
    "mid": {
      "value": "2998.15",
      "updated_at": "2026-12-16T13:23:00.515237Z"
    }
  }
}
```

That is a part of the answer.

A wrong value is refused before anything runs, and so is a misspelled name.

## Keep it

A task started by hand is gone when the engine stops. To start it every time, add it to `engine.sim.toml`:

```toml
[[tasks]]
process = "mid"
id      = "eth"
args    = { market = "sim:perp:ETH", every = 5 }
```

## Recap

Params are typed fields on a class. The engine checks them and turns them into the start form, and `[[tasks]]` in the config starts tasks with them.

More in [Params and name](../concepts/processes.md#params-and-name) and [Configuration](../reference/configuration.md).

<!-- next -->

---

← [State](state.md) · **Next:** [Requirements](requirements.md) →

<!-- /next -->
