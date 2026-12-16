"""The per-process metrics registry: accumulators keyed by (task, metric, labels), swapped every flush."""

from typing_extensions import TYPE_CHECKING, Any, Callable, Protocol
from bisect import bisect_left
from contextvars import Context
from dataclasses import dataclass, field
import asyncio
import logging
import math
import time

from .buckets import sparse

if TYPE_CHECKING:
  from .decl import Metric
  from .resolve import Resolved

logger = logging.getLogger(__name__)

FLUSH_INTERVAL = 2.0
MAX_KEYS = 5000
"""Default open accumulators per OS process: more are dropped at emit, before they are built, pickled and sent."""

Key = tuple[Any, ...]
"""(task, metric, label values in declared order)."""
Row = tuple[Any, ...]
"""(task, metric id, def_hash, account, venue, market, kind, n, sum, min, max, last,
buckets, extra, range, meta).

A gauge's n is covered seconds and sum the integral of its value. `meta` holds
the resolved `warn`, `bad`, `every`, a gauge's `set_at` (wall time of its last
real set), `quote` and `capped`, or is None."""

_isfinite = math.isfinite


class Clock(Protocol):
  """Time for metrics only: `mono()` measures durations, `wall()` stamps windows."""

  def mono(self) -> float: ...
  def wall(self) -> float: ...


@dataclass(eq=False)
class SystemClock:
  """`time.monotonic` (the stdlib loop's clock) and `time.time`."""

  mono: Callable[[], float] = time.monotonic
  wall: Callable[[], float] = time.time


@dataclass(eq=False)
class ManualClock:
  """A clock tests move by hand."""

  now_mono: float = 0.0
  now_wall: float = 1_700_000_000.0

  def mono(self) -> float:
    return self.now_mono

  def wall(self) -> float:
    return self.now_wall

  def advance(self, seconds: float):
    self.now_mono += seconds
    self.now_wall += seconds


class CounterAcc:
  __slots__ = ('n', 'sum', 'res')

  def __init__(self, res: 'Resolved | None'):
    self.n = 0
    self.sum = 0.0
    self.res = res


class GaugeAcc:
  """Time-weighted: `sum` is the integral of the value over `n` covered seconds."""

  __slots__ = ('n', 'sum', 'min', 'max', 'last', 't', 'set_at', 'res')

  def __init__(self, res: 'Resolved | None'):
    self.n = 0.0
    self.sum = 0.0
    self.min = math.inf
    self.max = -math.inf
    self.last = math.nan
    self.t = math.nan
    """`mono()` the current value holds since (or the last flush)."""
    self.set_at = math.nan
    """`wall()` of the last real set."""
    self.res = res

  def close(self, now: float):
    """Account the current value up to `now`."""
    dt = now - self.t
    if dt > 0:
      self.n += dt
      self.sum += self.last * dt
    self.t = now

  def carry(self, now: float) -> 'GaugeAcc':
    """A fresh window holding the current value from `now`."""
    acc = GaugeAcc(self.res)
    acc.min = acc.max = acc.last = self.last
    acc.t, acc.set_at = now, self.set_at
    return acc


class HistogramAcc:
  __slots__ = ('n', 'sum', 'min', 'max', 'last', 'counts', 'bounds', 'res')

  def __init__(self, res: 'Resolved'):
    self.n = 0
    self.sum = 0.0
    self.min = math.inf
    self.max = -math.inf
    self.last = math.nan
    self.res = res
    self.bounds = res.bounds
    self.counts = [0] * (len(res.bounds) + 1)


Acc = CounterAcc | GaugeAcc | HistogramAcc


@dataclass(eq=False)
class Registry:
  """One OS process's open accumulators. Emit is a dict lookup plus arithmetic."""

  process: str = 'manager'
  """`manager` or `w<N>`: the process label of every row."""
  clock: Clock = field(default_factory=SystemClock)
  enabled: bool = True
  """Off: no accumulator opens, so every emit is a no-op."""
  data: dict[Key, Acc] = field(default_factory=dict)
  labelsets: dict[tuple[str, int], set[tuple[Any, ...]]] = field(default_factory=dict)
  """Label sets per (task, metric) in the current attempt; cleared by `end(task)`."""
  capped: set[tuple[str, int]] = field(default_factory=set)
  """(task, metric) that dropped a label set this flush window: their rows are flagged."""
  finished: list[tuple[Key, Acc]] = field(default_factory=list)
  """Gauges of ended attempts: emitted once more by the next take, then forgotten."""
  collectors: list[Callable[[], None]] = field(default_factory=list)
  """Called before every take, e.g. to sample CPU and RSS."""
  warned: set[str] = field(default_factory=set)
  """Metrics whose drops were logged (once each)."""
  max_keys: int = MAX_KEYS
  """Open accumulators at most, set from `max_series`; `metrics.dropped` itself is always kept."""

  def open(self, key: Key, metric: 'Metric', res: 'Resolved | None') -> Acc | None:
    """A new accumulator, unless disabled, past the label-set cap or a histogram without bounds."""
    if not self.enabled:
      return None
    task, _, labels = key
    if len(self.data) >= self.max_keys and key[1] is not dropped_metric():
      self.drop(metric, f'more than {self.max_keys} series in this process')
      return None
    if labels:
      seen = self.labelsets.setdefault((task, id(metric)), set())
      if labels not in seen:
        if len(seen) >= metric.cap:
          self.capped.add((task, id(metric)))
          self.drop(metric, f'more than {metric.cap} label sets for {task!r}')
          return None
        seen.add(labels)
    res = res or metric.resolve(None)
    if metric.kind == 'counter':
      acc: Acc = CounterAcc(res)
    elif metric.kind == 'gauge':
      acc = GaugeAcc(res)
    elif res.bounds:
      acc = HistogramAcc(res)
    else:
      self.drop(metric, 'no valid range for these params')
      return None
    self.data[key] = acc
    return acc

  def count(self, key: Key, metric: 'Metric', n: float, res: 'Resolved | None' = None):
    if not self.enabled:
      return
    try:
      n = float(n)
      if not _isfinite(n):
        return self.drop(metric, f'non-finite value {n!r}')
      acc = self.data.get(key) or self.open(key, metric, res)
      if acc is not None:
        acc.n += 1  # type: ignore[union-attr]
        acc.sum += n  # type: ignore[union-attr]
    except Exception as exc:
      self.drop(metric, f'{type(exc).__name__}: {exc}')

  def gauge(
    self, key: Key, metric: 'Metric', value: float, res: 'Resolved | None' = None
  ):
    if not self.enabled:
      return
    try:
      value = float(value)
      if not _isfinite(value):
        return self.drop(metric, f'non-finite value {value!r}')
      acc: Any = self.data.get(key) or self.open(key, metric, res)
      if acc is not None:
        now = self.clock.mono()
        if acc.last == acc.last:  # not NaN: close the previous value's interval
          acc.close(now)
        acc.t = now
        acc.last = value
        acc.set_at = self.clock.wall()
        if value < acc.min:
          acc.min = value
        if value > acc.max:
          acc.max = value
    except Exception as exc:
      self.drop(metric, f'{type(exc).__name__}: {exc}')

  def observe(
    self, key: Key, metric: 'Metric', value: float, res: 'Resolved | None' = None
  ):
    if not self.enabled:
      return
    try:
      value = float(value)
      if not _isfinite(value):
        return self.drop(metric, f'non-finite value {value!r}')
      acc: Any = self.data.get(key) or self.open(key, metric, res)
      if acc is not None:
        acc.counts[bisect_left(acc.bounds, value)] += 1
        acc.n += 1
        acc.sum += value
        acc.last = value
        if value < acc.min:
          acc.min = value
        if value > acc.max:
          acc.max = value
    except Exception as exc:
      self.drop(metric, f'{type(exc).__name__}: {exc}')

  def drop(self, metric: 'Metric', reason: str):
    """Count a dropped emit in `metrics.dropped`, logging the first per metric."""
    METRICS_DROPPED = dropped_metric()
    key = ('', METRICS_DROPPED, ())
    acc: Any = self.data.get(key) or self.open(key, METRICS_DROPPED, None)
    if acc is not None:
      acc.n += 1
      acc.sum += 1
    name = metric.id
    if name not in self.warned:
      self.warned.add(name)
      logger.warning(
        'metric %s: dropped (%s); further drops counted only', name, reason
      )

  def end(self, task: str):
    """An attempt of `task` ended: its gauges are emitted once more, then no longer repeated, and its label-set caps reset."""
    now = self.clock.mono()
    for seen in [k for k in self.labelsets if k[0] == task]:
      del self.labelsets[seen]
    for key in [k for k in self.data if k[0] == task]:
      acc = self.data[key]
      if isinstance(acc, GaugeAcc):
        del self.data[key]
        acc.close(now)
        self.finished.append((key, acc))

  def take(self) -> list[Row]:
    """Run the collectors, then swap out every open accumulator as rows.

    Live gauges are closed at now and carried into the next window with their
    last value, so each flush re-emits them until their attempt ends.
    """
    for collect in self.collectors:
      try:
        collect()
      except Exception:
        logger.exception('metrics collector %r failed', collect)
    now = self.clock.mono()
    data, self.data = self.data, {}
    finished, self.finished = self.finished, []
    capped, self.capped = self.capped, set()
    rows: list[Row] = []
    for key, acc in finished:
      self.add_row(rows, key, acc, capped)
    for key, acc in data.items():
      if isinstance(acc, GaugeAcc):
        acc.close(now)
        if not self.add_row(rows, key, acc, capped):
          continue  # a bad row is not carried: it would fail every flush
        self.data[key] = acc.carry(now)
      else:
        self.add_row(rows, key, acc, capped)
    return rows

  def add_row(
    self, rows: list[Row], key: Key, acc: Acc, capped: set[tuple[str, int]]
  ) -> bool:
    """Append one accumulator's row; one that fails (e.g. a label whose `str()` raises) goes to `metrics.dropped`."""
    try:
      rows.append(row(key, acc, capped))
      return True
    except Exception as exc:
      self.drop(key[1], f'{type(exc).__name__}: {exc}')
      return False

  def reset(self):
    """Forget everything (tests)."""
    self.data.clear()
    self.labelsets.clear()
    self.capped.clear()
    self.finished.clear()
    self.warned.clear()


def dropped_metric() -> 'Metric':
  from .builtin import METRICS_DROPPED

  return METRICS_DROPPED


def row(
  key: Key,
  acc: Acc,
  capped: 'set[tuple[str, int]] | frozenset[tuple[str, int]]' = frozenset(),
  /,
) -> Row:
  """A plain, picklable row of one accumulator."""
  task, metric, values = key
  labels = dict(zip(metric.labels, values))
  extra = ''
  if metric.extra_name is not None:
    extra = label(values[len(metric.labels)])
  head = (
    task,
    metric.id,
    metric.def_hash,
    label(labels.get('account')),
    label(labels.get('venue')),
    label(labels.get('market')),
    metric.kind,
  )
  res = acc.res
  meta: dict[str, Any] = dict(res.meta) if res is not None and res.meta else {}
  if metric.unit == 'quote' and values and values[-1]:
    meta['quote'] = values[-1]
  if (task, id(metric)) in capped:
    meta['capped'] = True
  span = '' if res is None else res.range
  if isinstance(acc, CounterAcc):
    return (
      *head,
      acc.n,
      acc.sum,
      acc.sum,
      acc.sum,
      acc.sum,
      None,
      extra,
      span,
      meta or None,
    )
  if isinstance(acc, GaugeAcc):
    if acc.set_at == acc.set_at:
      meta['set_at'] = acc.set_at
    return (
      *head,
      acc.n,
      acc.sum,
      acc.min,
      acc.max,
      acc.last,
      None,
      extra,
      span,
      meta or None,
    )
  buckets = sparse(acc.counts)
  return (
    *head,
    acc.n,
    acc.sum,
    acc.min,
    acc.max,
    acc.last,
    buckets,
    extra,
    span,
    meta or None,
  )


def label(value: Any, /) -> str:
  """A label value as stored: absent or None is `''`."""
  return '' if value is None else str(value)


registry = Registry()
"""This OS process's registry."""


@dataclass(eq=False)
class Flusher:
  """Every `interval`, swap the registry and hand its rows to `send(wall_ts, rows)`.

  When `ready()` is false (a backlogged link) the frame is skipped: deltas
  carry over to the next one.
  """

  send: Callable[[float, list[Row]], object]
  interval: float = FLUSH_INTERVAL
  ready: Callable[[], bool] = lambda: True
  source: Registry = field(default_factory=lambda: registry)
  task: 'asyncio.Task[None] | None' = None

  async def __aenter__(self):
    self.task = asyncio.create_task(self.run(), name='metrics:flush', context=Context())
    return self

  async def __aexit__(self, *_: object):
    if self.task is not None:
      self.task.cancel()
      await asyncio.gather(self.task, return_exceptions=True)
      self.task = None
    self.flush()

  def flush(self):
    try:
      rows = self.source.take()
      if rows:
        self.send(self.source.clock.wall(), rows)
    except Exception:
      logger.exception('metrics flush failed')

  async def run(self):
    while True:
      await asyncio.sleep(self.interval)
      if self.ready():
        self.flush()
