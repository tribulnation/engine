"""The metrics sink: rows from every process into open 10 s windows, the live feed and the store."""

from collections import deque
from collections.abc import Callable
from contextvars import Context
from dataclasses import dataclass, field
from functools import lru_cache
import asyncio
import contextlib
import logging
import time

from typing_extensions import Any

from tribulnation.engine.metrics import buckets
from tribulnation.engine.metrics.builtin import METRICS_DROPPED
from tribulnation.engine.metrics.registry import Row
from tribulnation.engine.metrics.resolve import parse_range

from .metrics_store import MetricsStore, SeriesKey
from .metrics_window import DEFAULT_STAT, Win, stat

log = logging.getLogger(__name__)

GRACE = 3.0
"""Seconds past a window's end before it closes: frames from workers may lag a flush."""
SPARK = 15 * 60
"""Seconds of sparkline kept per series."""
RECENT = 60
"""Seconds of closed windows behind a series' current value."""
PRUNE_INTERVAL = 60.0
IDLE = 86_400
"""Seconds without a row before a series is evicted to make room past `max_series`."""
QUEUE_SIZE = 256

Frame = tuple[str, float, list[Row]]
"""(host, wall time, rows): host is the OS process, `manager` or `w<N>`."""


@lru_cache(maxsize=256)
def linear_bounds(span: str, /) -> list[float] | None:
  """The bounds of a resolved `lo,hi` range."""
  try:
    parsed = parse_range(span)
  except ValueError:
    return None
  return None if parsed is None else list(buckets.linear_bounds(*parsed))


@dataclass(eq=False)
class Live:
  """One series in memory: its open window, recent closed ones and a sparkline."""

  id: int
  key: SeriesKey
  kind: str
  open: Win | None = None
  open_ts: int = 0
  closed: Win | None = None
  closed_ts: int = 0
  recent: deque[tuple[int, Win]] = field(default_factory=deque)
  spark: deque[tuple[int, float | None]] = field(default_factory=deque)
  wide: deque[tuple[int, Win]] = field(default_factory=deque)
  """Histograms only: the closed windows of the sparkline span, for a value when the last minute had none."""
  seen: float = 0.0
  """Wall time of the latest row."""
  meta: dict[str, Any] = field(default_factory=dict)
  """Resolved `warn`, `bad`, `every`, a gauge's `set_at` and `quote`, from the latest row."""
  capped_at: float = float('-inf')
  """Wall time of the latest frame in which its metric hit the label-set cap."""


@dataclass(eq=False)
class MetricsSink:
  """Receives rows (sync, never blocks), aggregates, writes and rolls up in the background.

  Args:
    store: The metrics file.
    resolve: A metric's definition by id, or None if unknown here.
  """

  store: MetricsStore
  resolve: Callable[[str], dict[str, Any] | None] = lambda _: None
  clock: Callable[[], float] = time.time
  queue: asyncio.Queue[Frame] = field(default_factory=lambda: asyncio.Queue(QUEUE_SIZE))
  live: dict[int, Live] = field(default_factory=dict)
  defs: dict[str, dict[str, Any]] = field(default_factory=dict)
  """The latest definition by metric id: resolved, else stored. Bands and text come from here."""
  hashed: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
  """Definitions by (metric id, def_hash): a series' bounds come from its own def_hash."""
  resolved: dict[str, str] = field(default_factory=dict)
  """def_hash of each metric id resolved from its class in this run: a stored def may be older (bands and text are not in `def_hash`)."""
  unresolved: set[tuple[str, str]] = field(default_factory=set)
  """(metric, def_hash) seen in rows that the loaded classes don't define (an older def)."""
  rolled: dict[int, int] = field(default_factory=dict)
  """Start of the latest rolled-up bucket, per coarser tier."""
  pending: list[tuple[int, int, Win]] = field(default_factory=list)
  """Closed windows not yet written."""
  pending_meta: dict[int, dict[str, Any]] = field(default_factory=dict)
  """Series metadata changed since it was saved."""
  dropped: int = 0
  evict_after: float = float('-inf')
  """No eviction before this wall time: set an hour ahead when none was idle."""
  refused: set[str] = field(default_factory=set)
  """Metrics already logged as refused at `max_series`."""
  failed: bool = False
  """Set when the store failed: the sink then only keeps live windows."""
  worker: 'asyncio.Task[None] | None' = None

  @property
  def step(self) -> int:
    return self.store.tiers[0][0]

  async def open(self):
    """Open the store, re-roll the last coarse buckets and reload the last 15 minutes."""
    await self.store.open()
    self.hashed.update(await self.store.load_defs())
    for (metric, _), data in self.hashed.items():
      self.defs[metric] = data
    now = self.clock()
    await self.store.reroll(now)
    for step, _ in self.store.tiers[1:]:
      self.rolled[step] = int(now // step * step) - step
    for sid, ts, win in await self.store.points(self.step, now - SPARK, now + 1):
      if (live := self.series(sid)) is not None:
        self.closed(live, ts, win)
    self.worker = asyncio.create_task(
      self.run(), name='metrics:sink', context=Context()
    )

  async def close(self):
    if self.worker is not None:
      self.worker.cancel()
      with contextlib.suppress(asyncio.CancelledError):
        await self.worker
      self.worker = None
    with contextlib.suppress(Exception):
      while not self.queue.empty():
        await self.ingest(*self.queue.get_nowait())
      await self.close_due(float('inf'))
      if not self.failed:
        await self.roll(self.clock(), final=True)
    await self.store.close()

  def receive(self, host: str, ts: float, rows: list[Row]):
    """Take a frame of rows; a full queue drops it into `metrics.dropped`."""
    try:
      self.queue.put_nowait((host, ts, rows))
    except asyncio.QueueFull:
      self.dropped += len(rows)
      METRICS_DROPPED.of().inc(len(rows))

  def series(self, sid: int) -> Live | None:
    if (live := self.live.get(sid)) is None and (entry := self.store.keys.get(sid)):
      live = self.live[sid] = Live(sid, *entry, meta=dict(self.store.meta.get(sid, {})))
    return live

  async def run(self):
    last_prune = self.clock()
    while True:
      frame = None
      with contextlib.suppress(TimeoutError):
        frame = await asyncio.wait_for(self.queue.get(), 1.0)
      try:
        if frame is not None:
          await self.ingest(*frame)
        while not self.queue.empty():
          await self.ingest(*self.queue.get_nowait())
        now = self.clock()
        await self.close_due(now)
        if not self.failed:
          await self.roll(now)
          if now - last_prune >= PRUNE_INTERVAL:
            last_prune = now
            await self.prune(now)
      except Exception:
        if not self.failed:
          log.exception('metrics store failed: keeping live windows only')
        self.failed = True
        self.pending.clear()

  async def ingest(self, host: str, ts: float, rows: list[Row]):
    """Merge a frame into each series' open window; rows cover the flush before `ts`."""
    bucket = int((ts - 1.0) // self.step * self.step)
    for row in rows:
      task, metric, def_hash, account, venue, market, kind = row[:7]
      extra, span, meta = row[13:16] if len(row) >= 16 else ('', '', None)
      key: SeriesKey = (
        host,
        metric,
        def_hash,
        task,
        account,
        venue,
        market,
        extra,
        span,
        task.partition('/')[0],
      )
      try:
        sid = self.store.ids.get(key)
        if sid is None and not self.failed:
          sid = await self.store.series_id(key, kind)
          if sid is None and await self.evict(ts):
            sid = await self.store.series_id(key, kind)
      except Exception:
        log.exception('metrics store failed: keeping live windows only')
        self.failed = True
        continue
      if sid is None and self.failed:
        continue
      if sid is None:
        self.dropped += 1
        METRICS_DROPPED.of().inc()
        if metric not in self.refused:
          self.refused.add(metric)
          log.warning(
            'metrics: max_series (%d) is full of series seen within %d h; '
            'new series of %s go to metrics.dropped',
            self.store.config.max_series,
            IDLE // 3600,
            metric,
          )
        continue
      await self.define(metric, def_hash)
      live = self.series(sid)
      assert live is not None
      live.seen = ts
      if meta:
        if meta.get('capped'):
          live.capped_at = ts
        live.meta = {k: v for k, v in meta.items() if k != 'capped'}
      if live.open is not None and live.open_ts < bucket:
        self.close_live(live)
      if live.open is None:
        live.open, live.open_ts = Win(), max(bucket, live.closed_ts + self.step)
      live.open.add_row(row)
    await self.write_pending()

  async def evict(self, now: float) -> bool:
    """Delete every series without a row for `IDLE`, to make room past `max_series`."""
    if now < self.evict_after:
      return False
    keep = {
      sid
      for sid, live in self.live.items()
      if live.open is not None or now - live.seen <= IDLE
    }
    gone = await self.store.evict(now - IDLE, keep)
    for sid in gone:
      self.live.pop(sid, None)
    if not gone:
      self.evict_after = now + 3600
    return bool(gone)

  async def define(self, metric: str, def_hash: str):
    """Keep the definition of a newly seen (metric, def_hash), here and in `metric_defs`."""
    key = (metric, def_hash)
    if self.resolved.get(metric) == def_hash or key in self.unresolved:
      return
    data = self.resolve(metric)
    if data is None:
      self.unresolved.add(key)
      return
    current = data.get('def_hash', def_hash)
    self.defs[metric] = data
    self.resolved[metric] = current
    self.hashed[metric, current] = data
    if current != def_hash:
      # Rows of an older definition (e.g. a changed range): never store this def under it.
      self.unresolved.add(key)
    if not self.failed:
      await self.store.save_def(
        metric, metric.partition(':')[0] if ':' in metric else '', current, data
      )

  def bounds(self, key: SeriesKey) -> list[float] | None:
    """Histogram bounds of a series: from its resolved range, else its own definition; None if unknown."""
    if key[8]:
      return linear_bounds(key[8])
    return (self.hashed.get((key[1], key[2])) or {}).get('bounds')

  def bands(
    self, metric: str, meta: dict[str, Any] | None = None
  ) -> dict[str, Any] | None:
    """A metric's bands, with a series' resolved `warn` and `bad`; None without any threshold.

    Either threshold may be null (a bad-only band, such as a fill-edge histogram with only `bad`).
    """
    bands = (self.defs.get(metric) or {}).get('bands')
    if bands is None:
      return None
    if meta:
      bands = {**bands, **{k: meta[k] for k in ('warn', 'bad') if k in meta}}
    if bands.get('warn') is None and bands.get('bad') is None:
      return None
    return bands

  def stat_on(self, live: Live) -> str:
    """The statistic a series' value and sparkline show: its bands' `on`, else the mean for a bool gauge (uptime, share of time), else the kind's default."""
    bands = self.bands(live.key[1], live.meta)
    if bands:
      return bands['on']
    if (
      live.kind == 'gauge' and (self.defs.get(live.key[1]) or {}).get('unit') == 'bool'
    ):
      return 'mean'
    return DEFAULT_STAT[live.kind]

  async def close_due(self, now: float):
    """Close every open window whose end is `GRACE` past."""
    for live in list(self.live.values()):
      if live.open is not None and live.open_ts + self.step + GRACE <= now:
        self.close_live(live)
    await self.write_pending()

  def close_live(self, live: Live):
    win, ts = live.open, live.open_ts
    live.open = None
    if win is not None:
      self.closed(live, ts, win)
      self.pending.append((live.id, ts, win))
      if live.meta and live.meta != self.store.meta.get(live.id):
        self.pending_meta[live.id] = dict(live.meta)

  async def write_pending(self):
    points, self.pending = self.pending, []
    meta, self.pending_meta = self.pending_meta, {}
    if points and not self.failed:
      await self.store.write(self.step, points)
    if meta and not self.failed:
      await self.store.save_meta(meta)

  def closed(self, live: Live, ts: int, win: Win):
    """Record a closed window in memory: last closed, recent and sparkline."""
    live.closed, live.closed_ts = win, ts
    live.seen = max(live.seen, ts + self.step)
    live.recent.append((ts, win))
    while live.recent and live.recent[0][0] <= ts - RECENT:
      live.recent.popleft()
    live.spark.append((ts, self.spark_value(live, win)))
    while live.spark and live.spark[0][0] <= ts - SPARK:
      live.spark.popleft()
    if live.kind == 'histogram':
      if win.n:
        live.wide.append((ts, win))
      while live.wide and live.wide[0][0] <= ts - SPARK:
        live.wide.popleft()

  def spark_value(self, live: Live, win: Win) -> float | None:
    on = self.stat_on(live)
    return stat(win, on, kind=live.kind, step=self.step, bounds=self.bounds(live.key))

  async def prune(self, now: float):
    """Prune the store; forget series it deleted, keeping those with an open window or seen lately."""
    keep = {
      sid
      for sid, live in self.live.items()
      if live.open is not None or now - live.seen <= SPARK
    }
    for sid in await self.store.prune(now, keep):
      self.live.pop(sid, None)
    for live in self.live.values():
      if live.open is None and now - live.seen > SPARK:
        trim(live, now)

  async def roll(self, now: float, final: bool = False):
    """Roll each finished coarser bucket up from the tier below, once its windows closed.

    `final` (at close) also rolls the current, partial buckets: `reroll` redoes them at open.
    """
    tiers = self.store.tiers
    for (finer, _), (coarser, _) in zip(tiers, tiers[1:]):
      ready = int((now - self.step - GRACE) // coarser * coarser) - coarser
      if final:
        ready = int(now // coarser * coarser)
      start = self.rolled.get(coarser, ready - coarser) + coarser
      while start <= ready:
        await self.store.rollup(finer, coarser, start)
        self.rolled[coarser] = start
        start += coarser


def trim(live: Live, now: float):
  """Drop windows older than the sparkline span from a quiet series: `closed` only trims on a new window."""
  for windows, span in ((live.recent, RECENT), (live.spark, SPARK), (live.wide, SPARK)):
    while windows and windows[0][0] <= now - span:
      windows.popleft()
