"""Runtime diagnostics: memory snapshots and periodic event-loop, CPU and GC summaries.

`Instrumentation` runs around a process's main coroutine (the manager's and the
gateway's) and logs one summary line per window through the
`tribulnation.engine.diagnostics` logger: event-loop lag percentiles, process and
loop-thread CPU as % of one core, RSS, GC pauses per generation, and any latency
histograms that code registered with `latency(name)`. Every summary reports the
GC settings in effect (`gc_tuning.format_gc_settings`). A `stalls.StallSampler`
logs the loop thread's stack during long stalls.
"""

from bisect import bisect_left
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing_extensions import Any, TypedDict
import asyncio
import gc
import logging
import math
import os
import time

from tribulnation.engine.gc_tuning import format_gc_settings
from tribulnation.engine.stalls import StallSampler

logger = logging.getLogger(__name__)


def memory_snapshot(*, extra: dict[str, Any] | None = None):
  """Return JSON-serializable memory diagnostics for the current process."""
  status = proc_status()
  data: dict[str, Any] = {
    'pid': os.getpid(),
    'rss': status.get('VmRSS'),
    'rss_hwm': status.get('VmHWM'),
    'vms': status.get('VmSize'),
    'threads': status.get('Threads'),
    'fds': fd_count(),
    'asyncio_tasks': asyncio_task_count(),
    'smaps': smaps_rollup(),
  }
  if extra:
    data.update(extra)
  return data


def asyncio_task_count() -> int | None:
  try:
    return len(asyncio.all_tasks())
  except RuntimeError:
    return None


def fd_count() -> int | None:
  try:
    return len(list(Path('/proc/self/fd').iterdir()))
  except FileNotFoundError:
    return None


def proc_status() -> dict[str, int]:
  try:
    text = Path('/proc/self/status').read_text()
  except FileNotFoundError:
    return {}

  status: dict[str, int] = {}
  for line in text.splitlines():
    key, _, value = line.partition(':')
    if key not in {'VmRSS', 'VmHWM', 'VmSize', 'Threads'}:
      continue
    parts = value.strip().split()
    if not parts:
      continue
    n = int(parts[0])
    status[key] = n * 1024 if len(parts) > 1 and parts[1] == 'kB' else n
  return status


def smaps_rollup() -> dict[str, int]:
  try:
    text = Path('/proc/self/smaps_rollup').read_text()
  except FileNotFoundError:
    return {}

  keys = {
    'Rss',
    'Pss',
    'Shared_Clean',
    'Shared_Dirty',
    'Private_Clean',
    'Private_Dirty',
    'Referenced',
    'Anonymous',
    'LazyFree',
    'AnonHugePages',
    'ShmemPmdMapped',
    'FilePmdMapped',
    'Shared_Hugetlb',
    'Private_Hugetlb',
    'Swap',
    'SwapPss',
    'Locked',
  }
  result: dict[str, int] = {}
  for line in text.splitlines():
    key, _, value = line.partition(':')
    if key not in keys:
      continue
    parts = value.strip().split()
    if not parts:
      continue
    n = int(parts[0])
    result[key] = n * 1024 if len(parts) > 1 and parts[1] == 'kB' else n
  return result


BOUNDS: tuple[float, ...] = tuple(50e-6 * 1.25**i for i in range(64))
"""Histogram bucket upper bounds in seconds: 50 µs to about 80 s, 25% apart."""


@dataclass(eq=False)
class Histogram:
  """Durations in seconds over fixed log-spaced buckets: bounded memory, cheap `record`.

  Quantiles are the upper bound of the bucket holding the rank (at most 25% above
  the true value), clamped to the exact min and max.
  """

  counts: list[int] = field(default_factory=lambda: [0] * (len(BOUNDS) + 1))
  count: int = 0
  total: float = 0.0
  min: float = math.inf
  max: float = -math.inf

  def record(self, value: float):
    """Count one duration (seconds). Negative values, e.g. from clock skew, land in the first bucket."""
    self.counts[bisect_left(BOUNDS, value)] += 1
    self.count += 1
    self.total += value
    if value < self.min:
      self.min = value
    if value > self.max:
      self.max = value

  def quantile(self, q: float) -> float | None:
    """The approximate `q` quantile (nearest rank); None while empty."""
    if self.count:
      rank = max(math.ceil(q * self.count), 1)
      seen = 0
      for i, n in enumerate(self.counts):
        seen += n
        if seen >= rank:
          bound = BOUNDS[i] if i < len(BOUNDS) else self.max
          return min(max(bound, self.min), self.max)

  def take(self) -> 'Histogram':
    """A copy of the recorded values, leaving this histogram empty for the next window."""
    window = Histogram(
      counts=self.counts, count=self.count, total=self.total, min=self.min, max=self.max
    )
    self.counts = [0] * (len(BOUNDS) + 1)
    self.count, self.total, self.min, self.max = 0, 0.0, math.inf, -math.inf
    return window


latencies: dict[str, Histogram] = {}
"""Histograms registered with `latency`, summarized and reset by every `Instrumentation` window."""


def latency(name: str) -> Histogram:
  """The process-wide histogram `name`, created on first use and included in every summary.

  Examples:
    ```python
    lag = latency('binance.recv-E')
    lag.record(time.time() - ticker['E'] / 1000)
    ```
  """
  if (histogram := latencies.get(name)) is None:
    histogram = latencies[name] = Histogram()
  return histogram


@dataclass(eq=False)
class GcPauses:
  """Garbage-collection pauses per generation, timed through `gc.callbacks`."""

  clock: Callable[[], float] = time.perf_counter
  generations: tuple[Histogram, Histogram, Histogram] = field(
    default_factory=lambda: (Histogram(), Histogram(), Histogram())
  )
  started: float | None = None
  tap: Callable[[float], None] | None = None
  """Also called with each pause, e.g. to feed `proc.gc_pause`."""

  def callback(self, phase: str, info: dict[str, int]):
    """The `gc.callbacks` hook: time from each `start` to its `stop`."""
    if phase == 'start':
      self.started = self.clock()
    elif self.started is not None:
      pause = self.clock() - self.started
      self.generations[info['generation']].record(pause)
      self.started = None
      if self.tap is not None:
        self.tap(pause)

  def take(self) -> tuple[Histogram, Histogram, Histogram]:
    """The pauses since the last take, per generation."""
    gen0, gen1, gen2 = self.generations
    return gen0.take(), gen1.take(), gen2.take()


@dataclass(eq=False)
class Cpu:
  """CPU time between reads, as % of one core: the whole process and the calling thread."""

  clock: Callable[[], float] = time.monotonic
  process_clock: Callable[[], float] = time.process_time
  thread_clock: Callable[[], float] = time.thread_time
  last: tuple[float, float, float] = field(init=False)

  def __post_init__(self):
    self.last = (self.clock(), self.process_clock(), self.thread_clock())

  def read(self) -> tuple[float, float]:
    """Process and thread CPU % of one core since the previous read (or creation)."""
    now = (self.clock(), self.process_clock(), self.thread_clock())
    elapsed = max(now[0] - self.last[0], 1e-9)
    process = 100 * (now[1] - self.last[1]) / elapsed
    thread = 100 * (now[2] - self.last[2]) / elapsed
    self.last = now
    return process, thread


class Window(TypedDict):
  """What one `Instrumentation` window measured."""

  lag: Histogram
  """Event-loop lag: how late each probe sleep woke"""
  cpu: float
  """Process CPU, % of one core (every thread)"""
  loop_cpu: float
  """CPU of the event-loop thread, % of one core"""
  rss: int | None
  """Resident set size in bytes, None without `/proc`"""
  gc: tuple[Histogram, Histogram, Histogram]
  """GC pauses per generation"""
  gc_settings: str
  """GC settings in effect, from `format_gc_settings`"""
  latencies: dict[str, Histogram]
  """Registered latencies, by name"""


@dataclass(eq=False)
class Instrumentation:
  """Measures the running event loop and logs a summary every `interval` seconds.

  The lag probe sleeps `lag_interval` in a loop and records how late it wakes; any
  callback or coroutine step that holds the loop shows up as lag. Must be entered
  from the event-loop thread: loop CPU is that thread's CPU time.
  """

  interval: float = 60.0
  lag_interval: float = 0.1
  clock: Callable[[], float] = time.monotonic
  """The lag probe's clock (see `probe`)."""
  lag: Histogram = field(default_factory=Histogram)
  gc: GcPauses = field(default_factory=GcPauses)
  cpu: Cpu = field(init=False)
  sampler: StallSampler = field(init=False)
  tasks: list[asyncio.Task[None]] = field(default_factory=list)
  metrics: bool = True
  """Feed `proc.loop_lag`, `proc.gc_pause`, `proc.cpu` and `proc.rss`."""
  on_lag: Callable[[float], None] | None = None
  sample_cpu: Cpu | None = None

  async def __aenter__(self):
    self.cpu = Cpu()
    self.sampler = StallSampler()
    self.sampler.start()
    if self.metrics:
      self.attach_metrics()
    gc.callbacks.append(self.gc.callback)
    self.tasks = [
      asyncio.create_task(self.probe(), name='diagnostics-lag'),
      asyncio.create_task(self.report(), name='diagnostics-report'),
    ]
    return self

  async def __aexit__(self, *exc: object):
    self.sampler.close()  # first: the probe's last due time goes stale
    for task in self.tasks:
      task.cancel()
    await asyncio.gather(*self.tasks, return_exceptions=True)
    gc.callbacks.remove(self.gc.callback)
    if self.metrics:
      from tribulnation.engine.metrics.registry import registry

      if self.sample in registry.collectors:
        registry.collectors.remove(self.sample)

  def attach_metrics(self):
    """Feed lag and GC pauses to the registry, and sample CPU and RSS at every flush."""
    from tribulnation.engine.metrics.builtin import PROC_GC_PAUSE, PROC_LOOP_LAG
    from tribulnation.engine.metrics.registry import registry

    self.on_lag = PROC_LOOP_LAG.of().bind().observe
    self.gc.tap = PROC_GC_PAUSE.of().bind().observe
    self.sample_cpu = Cpu()
    registry.collectors.append(self.sample)

  def sample(self):
    """Registry collector: `proc.cpu` (share of one core) and `proc.rss` since the last flush."""
    from tribulnation.engine.metrics.builtin import PROC_CPU, PROC_RSS

    if self.sample_cpu is not None:
      cpu, _ = self.sample_cpu.read()
      PROC_CPU.of().set(cpu / 100)
    if (rss := proc_status().get('VmRSS')) is not None:
      PROC_RSS.of().set(rss)

  async def probe(self):
    """Record event-loop lag every `lag_interval`, forever.

    Timed with `clock`, `time.monotonic` (the stdlib loop's own clock), rather
    than `loop.time()`: uvloop's is cached per iteration in whole milliseconds.
    """
    while True:
      start = self.clock()
      self.sampler.due = time.monotonic() + self.lag_interval
      await asyncio.sleep(self.lag_interval)
      lag = max(self.clock() - start - self.lag_interval, 0.0)
      self.lag.record(lag)
      if self.on_lag is not None:
        self.on_lag(lag)
      self.sampler.lag = lag  # before the next `due`: the line reports it

  async def report(self):
    """Log a summary line every `interval`, forever."""
    while True:
      await asyncio.sleep(self.interval)
      logger.info('%s', format_window(self.take()))

  def take(self) -> Window:
    """Everything measured since the last take, resetting the window."""
    cpu, loop_cpu = self.cpu.read()
    return Window(
      lag=self.lag.take(),
      cpu=cpu,
      loop_cpu=loop_cpu,
      rss=proc_status().get('VmRSS'),
      gc=self.gc.take(),
      gc_settings=format_gc_settings(),
      latencies={name: h.take() for name, h in latencies.items()},
    )


@asynccontextmanager
async def instrumented(
  *, interval: float, lag_interval: float, metrics: bool = True
) -> AsyncIterator[None]:
  """Run the body under `Instrumentation`, or bare when `interval` is 0."""
  if interval > 0:
    async with Instrumentation(
      interval=interval, lag_interval=lag_interval, metrics=metrics
    ):
      yield
  else:
    yield


def format_window(window: Window) -> str:
  """One log line, e.g. `lag p50=0.2ms p99=1.1ms max=4.0ms n=600 | cpu 12.5% loop=10.1% rss=245.1MB | gc ... thresholds=700/10/10 frozen=0`."""
  rss = window['rss']
  parts = [
    f'lag {format_histogram(window["lag"])}',
    f'cpu {window["cpu"]:.1f}% loop={window["loop_cpu"]:.1f}%'
    + (f' rss={rss / 1e6:.1f}MB' if rss is not None else ''),
    'gc '
    + ' '.join(
      f'gen{gen}={h.count}/{format_seconds(h.total)}'
      for gen, h in enumerate(window['gc'])
    )
    + f' max={format_seconds(max(0.0, *(h.max for h in window["gc"])))}'
    + f' {window["gc_settings"]}',
    *(
      f'{name} {format_histogram(h)}'
      for name, h in window['latencies'].items()
      if h.count
    ),
  ]
  return ' | '.join(parts)


def format_histogram(histogram: Histogram) -> str:
  """`p50=… p90=… p99=… max=… n=…` (with `min=…` when negative, e.g. clock skew), or `n=0`."""
  if histogram.count:
    quantiles = ' '.join(
      f'p{round(q * 100)}={format_seconds(histogram.quantile(q) or 0.0)}'
      for q in (0.5, 0.9, 0.99)
    )
    low = f' min={format_seconds(histogram.min)}' if histogram.min < 0 else ''
    return f'{quantiles} max={format_seconds(histogram.max)}{low} n={histogram.count}'
  else:
    return 'n=0'


def format_seconds(seconds: float) -> str:
  """Milliseconds below one second, else seconds."""
  return f'{seconds * 1e3:.1f}ms' if abs(seconds) < 1 else f'{seconds:.2f}s'
