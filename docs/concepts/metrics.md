<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><a href="../tutorial/index.md">Tutorial</a></td>
<td align="center"><b>Concepts</b></td>
<td align="center"><a href="../strategies/index.md">Strategies</a></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><a href="../internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# Metrics and Diagnostics

The engine measures itself, its tasks and their venue calls, and shows them on the dashboard's Metrics page. Processes declare their own metrics next to their States.

## Declaring metrics

A metric is an unannotated class attribute of a process. `self.<name>` is its emit handle.

```python
import asyncio

from tribulnation.engine import BaseParams, MarketId, Process
from tribulnation.engine.metrics import Bands, Counter, Gauge, Histogram


class WatchParams(BaseParams):
  """What a `watch` task is started with."""

  market: MarketId
  """Market whose order book to read."""


class Watch(Process[WatchParams]):
  """Read one market's order book every second and measure it."""

  books = Counter('count', labels=('market',))
  """Order books read, per market."""
  spread = Gauge('bps', bands=Bands(on='last', warn=20, bad=50))
  """Best ask over best bid."""
  read_time = Histogram('s')
  """Time one order book read takes."""

  async def run(self):
    market = await self.sdk.market(self.params.market)
    while True:
      with self.read_time.time():
        book = await market.depth(levels=1)
      self.books.inc(market=self.params.market)
      self.spread.set(float(book.best_ask.price / book.best_bid.price - 1) * 10_000)
      await asyncio.sleep(1)
```

- **Counter**: counts events with `inc(n=1)`; shown as a rate.
- **Gauge**: a level set with `set(value)`; windows keep its time-weighted mean, minimum, maximum and last value.
- **Histogram**: a distribution fed by `observe(value)`, `time()` or `since(t0)`, giving p50, p90 and p99. Units other than seconds need `range=(lo, hi)`.

Labels are `account`, `venue` and `market`, plus one optional `extra` label with fixed values; each metric keeps at most 64 label sets per attempt. Thresholds may depend on params, such as `param('max_spread', 50)`. Declarations are checked when the class is created (`MetricError`) and by `tn engine check`.

An emit is synchronous, does no IO and never raises; one that can't be taken is dropped and counted in `metrics.dropped`. A metric's kind, unit and buckets form its `def_hash`; changing any of them starts a new series and leaves the old one readable.

## On the dashboard

The sample above is `docs/concepts/src/metrics/`. Its `engine.sim.toml` starts two tasks, `watch/btc` and `watch/eth`:

```bash
tn engine sim
```

Open **Metrics** in the **⋯** menu at the top right, then its **Processes** tab. Every metric your processes declare has a line, with one figure for all its tasks:

![The Processes tab of the Metrics page, with the three metrics of the watch process: Books, a rate per second, marked 1, Spread, about 30 bps and flagged as a warning, marked 2, and Read time p99, marked 3. Each has a small chart.](../media/concepts/metrics-processes.png)

1. `books`, a Counter, shows as a rate, added up over the tasks.
2. `spread`, a Gauge, shows the last value of its worst task. ETH's spread is 30 bps, over the `warn=20` band, so it is flagged.
3. `read_time`, a Histogram, shows its p99, also of the worst task.

Click `spread` for the metric's page. It shows the worst series with its bands (1) and a chart of its history. Under **Series**, click another task's to see that one (2). **About** has the attribute docstring and the value drawn on its bands.

![The page of the metric Spread. Marked 1: the value of watch/eth, about 30 bps, with "warn from 20 bps, bad from 50 bps". Below it, a chart of the last minutes. Marked 2: its two series, watch/eth, flagged as a warning, and watch/btc, about 2 bps.](../media/concepts/metric.png)

A series in its warn or bad band is also listed at the top of the Metrics page, above every tab:

![The top of the Metrics page: watch/eth with its Spread, about 30 bps, flagged as a warning and outlined in red. Below it, the Engine tab with the event loop lag, CPU, memory, GC pause and dropped values.](../media/concepts/metrics-page.png)

## Built-in metrics

| Family | Fed by | Examples |
| --- | --- | --- |
| `proc.*` | the manager and workers | loop lag, CPU, RSS, GC pauses |
| `task.*` | the runtime and the manager | `task.up`, `task.restarts`, `task.errors`, logged warnings and errors, loop and handler time, inbox depth |
| `worker.*` | workers | `worker.rpc`, `worker.replica` |
| `venue.*` | the SDK middleware of each attempt | `venue.calls`, `placed`, `replaced`, `cancelled`, `errors`, `rate_limited`, `rejected`, `write_rtt`, `read_rtt` |
| `metrics.dropped` | every process | emits that were dropped |

Venue metering counts only the outermost SDK call: one `place_orders` call adds one to `venue.calls` and the batch size to `venue.placed`. Streams and sync methods are not counted, and a call cancelled by a timeout, a stop or a lost dependency records nothing.

Series that can honestly be zero start at zero, such as a task's restart and error counters. When a metric has no data, the API says why: metrics disabled, the store unavailable, no workers, or no feeder task running.

## Storage

The manager and every worker flush their metrics every 2 s. The manager stores them in `<db stem>.metrics.db` next to the task store, by default as 10 s windows kept 1 hour, 1 minute windows kept 24 hours and 1 hour windows kept 30 days. `max_series` (default 5,000) caps the series kept, about 1 GB on disk at the default tiers.

When the store is full, a new series first deletes every series that has had no row for 24 hours. A running task's rare counter (restarts, errors) can be one of them; it comes back as a new series the next time it counts. A deleted series' history is no longer readable and leaves the disk as its tiers expire it, within 30 days at the default tiers. If no series is that old, the new series' rows go to `metrics.dropped` and the manager logs one warning per metric; the store looks again an hour later.

Points are stored in time order, which keeps disk writes low; reading one series scans every series in the range, about 250 ms for 24 hours of 1 minute windows at 2,000 series. The metrics file holds nothing else, so it can be deleted on its own.

## Diagnostics

The manager, the gateway and every worker log one summary line every `[daemon.diagnostics] interval` (60 s; 0 turns it off), through the `tribulnation.engine.diagnostics` logger:

```
lag p50=0.7ms p90=1.4ms p99=3.2ms max=12.5ms n=598 | cpu 23.4% loop=21.0% rss=245.1MB | gc gen0=412/9.1ms gen1=37/4.2ms gen2=1/18.5ms max=18.5ms thresholds=700/10/100 frozen=412.3k
```

`lag` is how late a 100 ms sleep wakes, `cpu` and `loop` are the process and its event-loop thread in percent of one core, and `gc` is collections and pause per generation. Code can add durations with `tribulnation.engine.diagnostics.latency(name).record(seconds)`.

When the lag probe is more than 50 ms late, a background thread samples the event-loop thread's stack until it wakes, and the same logger writes one WARNING with the stall's length, the loop thread's CPU share over the sampled time (near 100%: code computing; near 0%: a blocking call or a starved host) and the most common stack, innermost frame last. At most one such line is written per 10 s.

`/api/debug/memory` reports memory, threads, file descriptors and queue sizes of the manager process only.

## Tuning the loop

`[daemon] loop = "uvloop"` runs the engine's processes on uvloop, which needs the `uvloop` extra. `[daemon.gc]` sets the collector's `thresholds` (default `[700, 10, 100]`, so gen-2 collections are about ten times rarer than CPython's), then after `freeze_delay` (60 s) collects and calls `gc.freeze()`, so full collections skip long-lived objects. Workers freeze at once, before any task runs, since a frozen task attempt is never freed after a restart. `freeze_after_startup = false` skips the freeze. The summary's `frozen` is the number of objects frozen then, counted once.

<!-- next -->

---

← [Stacks](stacks.md) · **Next:** [Strategies](../strategies/index.md) →

<!-- /next -->
