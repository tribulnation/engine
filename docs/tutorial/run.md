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

# Full control: `run()`

Loops and handlers let the engine decide when your code runs. When you need to decide that yourself, write **`run()`**: one method that is the task's whole run.

`Mid` is a good case. Its loop asks the venue for a new order book on every pass. A venue can also push its books over a **stream**, one connection held open for as long as the task runs. A loop's body starts and ends on each pass, so it can't hold a connection open. `run()` can.

Change `mid.py`:

```python
"""Tutorial step 7: the same task with a hand-written `run()`, over a stream it holds open."""

from decimal import Decimal
import asyncio

from tribulnation.engine import BaseParams, MarketId, Process, State


class MidParams(BaseParams):
  """What a `mid` task is started with."""

  market: MarketId
  """Market whose order book to stream."""
  every: float = 1.0
  """Seconds between updates."""


class Mid(Process[MidParams]):
  """Stream one market's order book and keep its mid price in a State."""

  mid = State[Decimal | None](None)
  """The latest mid price; `None` until the first book arrives."""

  async def run(self):
    market = await self.sdk.market(self.params.market)
    async with market.depth_stream() as books:
      async for book in books:
        self.mid.set((book.best_bid.price + book.best_ask.price) / 2)
        await asyncio.sleep(self.params.every)
```

`setup()`, `pace()` and the loop are replaced by one method:

```python
async def run(self):
  market = await self.sdk.market(self.params.market)
  async with market.depth_stream() as books:
    async for book in books:
      self.mid.set((book.best_bid.price + book.best_ask.price) / 2)
      await asyncio.sleep(self.params.every)
```

1. The engine calls `run()` when a task starts, and the task runs until it returns or raises.
2. `depth_stream()` opens the stream, and the `async with` closes it when the task ends.
3. The stream gives the latest order book each time you ask, so sleeping between books is fine.
4. The pacing is yours: the `sleep()` is the timer the loop used to have.

Params, States, `restart` and `shutdown()` work the same either way. `quote.py` does not change, and can't tell the difference.

## Run it

The config still holds the rehearsal of the last step, so play it again:

```bash
tn engine sim -d 60
```

`mid/btc` keeps the same State, and `quote/btc` follows it as before. The rejects, the disconnect and the jump end the same way, with both tasks back and quoting. During the disconnect, the terminal shows the stream itself failing:

```
13:24:25  tribulnation.engine.runtime.supervisor    run failed
tribulnation.sdk.core.exc.NetworkError: NetworkError(sim: sim:perp:BTC depth stream dropped)
```

An error raised inside `run()` fails the task, exactly as one raised in a loop does.

## Either `run()` or loops

A process has `run()`, or it has loops and handlers, never both. The engine refuses a class that has both, as soon as it loads it:

```
TypeError: Mid overrides run() and declares loops (update); put start-up work in setup() and clean-up in shutdown(), or declare no loops and handlers and write run() yourself
```

A process with its own `run()` also gets no `setup()` call: prepare at the top of `run()`, as `Mid` does.

## When to use it

Start with loops and handlers. They cover a timer, a value that changed in another task, and both at once, and the engine keeps the timing.

Write `run()` when the shape of the work is your own:

1. A stream you hold open and drive yourself, as here.
2. Pacing that is not a timer or a change of value: a burst, a backoff, a schedule.
3. Steps in sequence, such as place an order, wait for its fill, then place the next.

## Recap

`run()` is the whole run of a task, written by hand. A process has it, or has loops and handlers.

The fine print is in [Processes](../concepts/processes.md#run-and-shutdown) and [Loops and handlers](../concepts/processes.md#loops-and-handlers).

<!-- next -->

---

← [Rehearse with faults](faults.md) · **Next:** [Go live](go-live.md) →

<!-- /next -->
