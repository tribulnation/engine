"""What the metrics API serves: series summaries, live windows and history."""

from typing_extensions import Any
from dataclasses import dataclass, field
import asyncio
import math
import time

from tribulnation.engine.metrics import buckets
from tribulnation.engine.metrics.validate import band

from .metrics_sink import RECENT, SPARK, Live, MetricsSink
from .metrics_window import Win, fin, point, stat

MAX_POINTS = 600
CARRY = 15 * 60
"""Seconds a gauge's last value is carried forward."""


def band_state(bands: dict[str, Any] | None, value: float | None) -> str | None:
  if bands is None or value is None:
    return None
  return band(
    value, bands.get('warn'), bands.get('bad'), bands['worse'], bool(bands.get('abs'))
  )


def flag(sink: MetricsSink, live: Live, now: float, stale: bool) -> str | None:
  """`stale` (no data for 15 min, or a gauge not set for 3 x every), `capped` (label sets dropped lately), or None."""
  every, set_at = live.meta.get('every'), live.meta.get('set_at')
  if stale or (every and set_at is not None and now - set_at > 3 * every):
    return 'stale'
  if now - live.capped_at <= RECENT:
    return 'capped'
  return None


def summary(
  sink: MetricsSink, live: Live, now: float, alive: bool = False
) -> dict[str, Any]:
  """A series' current value (its band statistic over the last minute), p99, band and staleness.

  Only windows ending within the last minute count: a quiet counter's rate
  drops to 0. A histogram without samples in the last minute is judged on the
  15-minute sparkline span (`window` says which, `n` how many samples). A gauge
  carries its last value for `CARRY`. `alive`: its task (or host)
  still runs, so a quiet counter or histogram is never stale.
  """
  bounds, bands = sink.bounds(live.key), sink.bands(live.key[1], live.meta)
  on = sink.stat_on(live)
  merged = Win()
  first = None
  for ts, win in live.recent:
    if ts + sink.step <= now - RECENT:
      continue
    first = ts if first is None else first
    merged.merge(win)
  if live.open is not None:
    first = live.open_ts if first is None else first
    merged.merge(live.open)
  stale = now - live.seen > CARRY and not (alive and live.kind != 'gauge')
  window = RECENT
  if live.kind == 'histogram' and not merged.n and live.wide:
    wide, start = Win(), None
    for ts, win in live.wide:
      if ts + sink.step > now - SPARK:
        start = ts if start is None else start
        wide.merge(win)
    if wide.n:
      merged, window, first, stale = wide, SPARK, start, False
  covered = max(now - (first if first is not None else now), sink.step)
  if live.kind == 'counter':
    # A rate over at least the full minute: one event in a new series isn't 1/10 s.
    span = max(covered, RECENT)
    value = stat(merged, on, kind='counter', step=span, bounds=None) or 0.0
  elif stale or (live.kind == 'histogram' and not merged.n):
    value = None
  elif on == 'last' or not merged.n:
    latest = live.open or live.closed
    value = None if latest is None else fin(latest.last)
  else:
    value = stat(merged, on, kind=live.kind, step=covered, bounds=bounds)
  p99 = None
  if live.kind == 'histogram' and merged.n:
    p99 = stat(merged, 'p99', kind='histogram', step=covered, bounds=bounds)
  marked = flag(sink, live, now, stale)
  extra = {'n': merged.n, 'window': window} if live.kind == 'histogram' else {}
  return {
    'value': value,
    'stat': on,
    'p99': p99,
    **extra,
    'clip': clips(merged, bounds, on) if live.kind == 'histogram' else None,
    'band': band_state(bands, value),
    'flag': marked,
    'stale': marked == 'stale',
  }


def clips(win: Win, bounds: Any, on: str) -> dict[str, str] | None:
  """Quantiles (the value's stat and p99) that sit in the under or over slot: shown "<= lo" / ">= hi"."""
  if not bounds or not win.n:
    return None
  counts = win.dense(len(bounds) + 1)
  found = {}
  for name in {on, 'p99'} & {'p50', 'p90', 'p99'}:
    if (where := buckets.clip(counts, int(name[1:]) / 100)) is not None:
      found[name] = where
  return found or None


def series_fields(sink: MetricsSink, live: Live) -> dict[str, Any]:
  """A series' labels and per-series metadata, as `GET /api/metrics` and history give them."""
  host, metric, def_hash, task, account, venue, market, extra, span, process = live.key
  meta = live.meta
  return {
    'id': live.id,
    'metric': metric,
    'def_hash': def_hash,
    'host': host,
    'process': process or None,
    'task': task or None,
    'account': account or None,
    'venue': venue or None,
    'market': market or None,
    'extra': extra or None,
    'range': None if not span else [float(v) for v in span.split(',')],
    'kind': live.kind,
    'bands': sink.bands(metric, meta),
    'every': meta.get('every'),
    'set_at': meta.get('set_at'),
    'quote': meta.get('quote'),
  }


CHUNK = 50
"""Series per slice of work before yielding to the loop."""
YIELD_POINTS = 2000
"""Windows merged or formatted between yields, in `history`."""


def alive_check(
  sink: MetricsSink, now: float, running: 'set[str] | frozenset[str] | None'
):
  """Whether a series' task still runs (host scope: its host sent anything lately); None knows nothing."""
  if running is None:
    return lambda _live: False
  hosts = {live.key[0] for live in sink.live.values() if now - live.seen <= SPARK}
  return lambda live: live.key[3] in running if live.key[3] else live.key[0] in hosts


def shown(live: Live, now: float, alive: bool) -> bool:
  """Seen in the last 15 minutes, or its task still runs: a rare counter (pauses, restarts) stays."""
  return alive or now - live.seen <= SPARK


async def series_data(
  sink: MetricsSink, now: float, running: 'set[str] | frozenset[str] | None' = None
) -> list[dict[str, Any]]:
  """Every series seen in the last 15 minutes or of a running task, with its value, band and sparkline.

  Runs on the loop that owns the sink (never in a thread), yielding every `CHUNK` series.
  """
  found = []
  is_alive = alive_check(sink, now, running)
  for i, live in enumerate(list(sink.live.values())):
    if i and not i % CHUNK:
      await asyncio.sleep(0)
    alive = is_alive(live)
    if not shown(live, now, alive):
      continue
    found.append({
      **series_fields(sink, live),
      'seen': live.seen,
      **summary(sink, live, now, alive),
      'spark': [[ts, v] for ts, v in live.spark],
    })
  return found


@dataclass(eq=False)
class SeriesCache:
  """`series_data` computed at most once per `ttl` (the live feed's period), shared by every caller.

  Page loads and badge polls from any number of tabs then cost one summary
  pass per `ttl`; callers arriving during a pass wait for it.
  """

  ttl: float = 2.0
  clock: Any = time.time
  at: float = -math.inf
  sink: MetricsSink | None = None
  series: list[dict[str, Any]] = field(default_factory=list)
  pending: 'asyncio.Future[tuple[float, list[dict[str, Any]]]] | None' = None

  async def get(
    self, sink: MetricsSink, running: 'set[str] | frozenset[str] | None' = None
  ) -> tuple[float, list[dict[str, Any]]]:
    """(time computed, series) no older than `ttl`."""
    if self.sink is sink and self.clock() - self.at < self.ttl:
      return self.at, self.series
    if self.pending is None:
      self.pending = asyncio.ensure_future(self.compute(sink, running))
    return await asyncio.shield(self.pending)

  async def compute(
    self, sink: MetricsSink, running: 'set[str] | frozenset[str] | None'
  ) -> tuple[float, list[dict[str, Any]]]:
    try:
      now = self.clock()
      series = await series_data(sink, now, running)
      self.at, self.sink, self.series = now, sink, series
      return now, series
    finally:
      self.pending = None


def badge(series: list[dict[str, Any]]) -> dict[str, int]:
  """Counts by band and staleness, for the nav badge: no labels, values or sparklines."""
  return {
    'series': len(series),
    'bad': sum(s['band'] == 'bad' for s in series),
    'warn': sum(s['band'] == 'warn' for s in series),
    'stale': sum(bool(s['stale']) for s in series),
  }


async def window_data(
  sink: MetricsSink, now: float, running: 'set[str] | frozenset[str] | None' = None
) -> list[dict[str, Any]]:
  """The open and last closed window of every shown series, for the live feed; yields every `CHUNK` series."""
  found = []
  is_alive = alive_check(sink, now, running)
  for i, live in enumerate(list(sink.live.values())):
    if i and not i % CHUNK:
      await asyncio.sleep(0)
    alive = is_alive(live)
    if not shown(live, now, alive):
      continue
    bounds = sink.bounds(live.key)
    opened, closed = live.open, live.closed
    found.append({
      'id': live.id,
      'open': None
      if opened is None
      else point(live.open_ts, opened, bounds, live.kind),
      'closed': None
      if closed is None
      else point(live.closed_ts, closed, bounds, live.kind),
      **summary(sink, live, now, alive),
    })
  return found


def pick_tier(
  tiers: list[tuple[int, int]], start: float, end: float, now: float, limit: int
) -> int:
  """The finest tier with at most `limit` points over the range that still keeps its start."""
  for step, keep in tiers:
    # One step of slack: a range of exactly `keep` asked a moment ago still fits.
    if (end - start) / step <= limit and start >= now - keep - step:
      return step
  return tiers[-1][0]


async def history(
  sink: MetricsSink,
  metric: str,
  filters: dict[str, str | None],
  start: float,
  end: float,
  now: float,
  limit: int = MAX_POINTS,
  series_id: int | None = None,
) -> dict[str, Any]:
  """Points of every matching series (or only `series_id`); histograms also get merged buckets."""
  store = sink.store
  names = (
    'host',
    'metric',
    'def_hash',
    'task',
    'account',
    'venue',
    'market',
    'extra',
    'range',
    'process',
  )
  matching: dict[int, tuple[Any, ...]] = {}
  for sid, (key, kind) in store.keys.items():
    fields: dict[str, Any] = dict(zip(names, key))
    if series_id is not None and sid != series_id:
      continue
    if fields['metric'] == metric and all(
      value is None or fields[name] == value for name, value in filters.items()
    ):
      matching[sid] = (key, kind)
  tiers = store.tiers
  step = pick_tier(tiers, start, end, now, limit)
  windows: dict[int, dict[int, Win]] = {sid: {} for sid in matching}
  index = [s for s, _ in tiers].index(step)
  edge = end
  if index > 0:
    edge = min(
      end, sink.rolled.get(step, start) + step
    )  # later buckets aren't rolled yet
  for sid, ts, win in await store.points(step, start, edge, matching):
    windows[sid][ts] = win
  if index > 0 and edge < end:
    finer = tiers[index - 1][0]
    found = await store.points(finer, max(edge, start), end, matching)
    for i, (sid, ts, win) in enumerate(found):
      if i and not i % YIELD_POINTS:
        await asyncio.sleep(0)
      windows[sid].setdefault(ts // step * step, Win()).merge(win)
  if index == 0:
    for sid in matching:
      live = sink.live.get(sid)
      if live is not None and live.open is not None and start <= live.open_ts < end:
        windows[sid].setdefault(live.open_ts, Win()).merge(live.open)
  data = sink.defs.get(metric) or {}
  series = []
  done = 0
  for sid, (key, kind) in matching.items():
    if not windows[sid]:
      continue
    done += len(windows[sid])
    if done >= YIELD_POINTS:
      done = 0
      await asyncio.sleep(0)
    bounds = sink.bounds(key)
    live = sink.series(sid)
    if live is None or live.key != key:
      continue  # evicted while the points loaded
    fields = series_fields(sink, live)
    del fields['metric']
    entry: dict[str, Any] = {
      **fields,
      'bounds': bounds,
      'points': [point(ts, w, bounds, kind) for ts, w in sorted(windows[sid].items())],
    }
    if kind == 'histogram' and bounds:
      total = Win()
      for w in windows[sid].values():
        total.merge(w)
      entry['buckets'] = total.dense(len(bounds) + 1)
    series.append(entry)
  return {
    'metric': metric,
    'kind': data.get('kind'),
    'from': start,
    'to': end,
    'tier': step,
    'bounds': data.get('bounds'),
    'series': series,
  }
