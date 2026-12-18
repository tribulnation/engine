"""One aggregated metrics window and its statistics."""

from typing_extensions import Any, Collection, Sequence
import math

from tribulnation.engine.metrics import buckets
from tribulnation.engine.metrics.registry import Row

DEFAULT_STAT = {'counter': 'rate', 'gauge': 'last', 'histogram': 'p99'}
"""What a series' value and sparkline show without bands."""


class Win:
  """n/sum/min/max/last and sparse buckets; merging adds n, sum and buckets, combines min/max, keeps the later last.

  For a gauge n is covered seconds and sum the integral of its value (time-weighted);
  a gauge set just before a flush has n = 0 and a last.
  """

  __slots__ = ('n', 'sum', 'min', 'max', 'last', 'buckets')

  def __init__(self):
    self.n = 0
    self.sum = 0.0
    self.min = math.inf
    self.max = -math.inf
    self.last = math.nan
    self.buckets: dict[int, int] | None = None

  @classmethod
  def of_row(cls, row: Row, /) -> 'Win':
    win = cls()
    win.add_row(row)
    return win

  def add_row(self, row: Row, /):
    """Merge one registry row (a later one: its last wins)."""
    n, total, lo, hi, last, pairs = row[7:13]
    self.add(n, total, lo, hi, last, pairs)

  def add(
    self,
    n: int,
    total: float,
    lo: float | None,
    hi: float | None,
    last: float | None,
    pairs: 'Collection[tuple[int, int]] | None',
  ):
    if not n and (last is None or last != last):
      return
    self.n += n
    self.sum += total
    if lo is not None and lo < self.min:
      self.min = lo
    if hi is not None and hi > self.max:
      self.max = hi
    if last is not None:
      self.last = last
    if pairs:
      if self.buckets is None:
        self.buckets = {}
      buckets.merge(self.buckets, pairs)

  def merge(self, other: 'Win', /):
    """Fold in a later window."""
    pairs = None if other.buckets is None else other.buckets.items()
    self.add(other.n, other.sum, other.min, other.max, other.last, pairs)

  @classmethod
  def of_db(
    cls,
    n: int,
    total: float,
    lo: float,
    hi: float,
    last: float | None,
    blob: bytes | None,
  ):
    win = cls()
    win.add(n, total, lo, hi, last, buckets.unpack(blob))
    return win

  def db(
    self,
  ) -> tuple[int, float, float | None, float | None, float | None, bytes | None]:
    """(n, sum, min, max, last, buckets blob) for `metric_points`."""
    blob = None if self.buckets is None else buckets.pack(sorted(self.buckets.items()))
    return self.n, self.sum, fin(self.min), fin(self.max), fin(self.last), blob

  def dense(self, slots: int) -> list[int]:
    return buckets.dense((self.buckets or {}).items(), slots)


def fin(value: float) -> float | None:
  """JSON- and sqlite-safe: None for inf and NaN."""
  return value if math.isfinite(value) else None


def stat(
  win: Win | None, on: str, *, kind: str, step: float, bounds: Sequence[float] | None
) -> float | None:
  """One statistic of a window: rate (per second), last, mean, max or a quantile."""
  if win is None or not (win.n or math.isfinite(win.last)):
    return None
  if on == 'rate':
    return win.sum / step
  if on == 'last':
    return win.sum if kind == 'counter' else fin(win.last)
  if on == 'mean':
    return win.sum / win.n if win.n else fin(win.last)
  if on == 'max':
    return fin(win.max)
  if on in ('p50', 'p90', 'p99') and bounds:
    q = int(on[1:]) / 100
    return buckets.quantile(win.dense(len(bounds) + 1), bounds, q, win.min, win.max)
  return None


def point(
  ts: float, win: Win, bounds: Sequence[float] | None, kind: str = 'gauge'
) -> list[Any]:
  """A history point: [ts, n, mean, min, max, last, p50, p90, p99].

  A counter's `last` is the window total, as `stat(..., 'last')` gives it; a
  gauge's n is covered seconds and its mean time-weighted.
  """
  quantiles: list[float | None] = [None, None, None]
  if bounds and win.buckets:
    counts = win.dense(len(bounds) + 1)
    quantiles = [
      buckets.quantile(counts, bounds, q, win.min, win.max) for q in buckets.QUANTILES
    ]
  mean = win.sum / win.n if win.n else fin(win.last)
  last = win.sum if kind == 'counter' else fin(win.last)
  return [ts, win.n, mean, fin(win.min), fin(win.max), last, *quantiles]
