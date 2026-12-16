"""Per-instance metric values: bounds, thresholds and `every`, resolved from a task's params."""

from typing_extensions import TYPE_CHECKING, Any, Callable
from dataclasses import dataclass
import logging

from . import buckets
from .validate import finite

if TYPE_CHECKING:
  from .decl import Metric

logger = logging.getLogger(__name__)

_warned: set[str] = set()


@dataclass(frozen=True, eq=False)
class Resolved:
  """One attempt's values of a metric."""

  bounds: tuple[float, ...] = ()
  """Histogram bucket bounds; () for other kinds, or a histogram without a valid range (its emits drop)."""
  range: str = ''
  """`lo,hi` of a linear histogram: part of the series key."""
  meta: dict[str, Any] | None = None
  """Resolved `warn`, `bad` and `every`, as the series row carries them; None when empty."""


def resolve(metric: 'Metric', params: Any, /) -> Resolved:
  """Resolve `metric` for `params`; a failing function logs once and leaves its value unset."""
  meta: dict[str, Any] = {}
  every = value(metric, 'every', metric.every, params)
  if every is not None and every > 0:
    meta['every'] = every
  bands = metric.bands
  if bands is not None:
    warn = value(metric, 'warn', bands.warn, params)
    bad = value(metric, 'bad', bands.bad, params)
    if warn is not None:
      meta['warn'] = warn
    if bad is not None:
      meta['bad'] = bad
  if metric.kind != 'histogram':
    return Resolved(meta=meta or None)
  span = metric.range
  if callable(span):
    span = call(metric, 'range', span, params)
  if span is not None:
    try:
      lo, hi = (float(v) for v in span)  # type: ignore[union-attr]
    except Exception:
      lo = hi = float('nan')
    if finite(lo) and finite(hi) and lo < hi:
      return Resolved(buckets.linear_bounds(lo, hi), f'{lo!r},{hi!r}', meta or None)
    warn_once(
      metric, f'range {span!r} must be finite with lo < hi: its values are dropped'
    )
    return Resolved(meta=meta or None)
  bounds = buckets.log_bounds() if metric.unit == 's' else ()
  return Resolved(bounds, '', meta or None)


def value(metric: 'Metric', what: str, given: Any, params: Any, /) -> float | None:
  """A number, or a function of params called; None when absent, failing or not finite."""
  if given is None:
    return None
  if callable(given):
    given = call(metric, what, given, params)
  try:
    number = float(given)  # type: ignore[arg-type]
  except Exception:
    return None
  return number if finite(number) else None


def call(metric: 'Metric', what: str, fn: Callable[[Any], Any], params: Any, /) -> Any:
  try:
    return fn(params)
  except Exception as exc:
    warn_once(metric, f'{what} failed for these params ({type(exc).__name__}: {exc})')
    return None


def warn_once(metric: 'Metric', message: str, /):
  key = f'{metric.id}:{message}'
  if key not in _warned:
    _warned.add(key)
    logger.warning('metric %s: %s', metric.id or metric.name, message)


def parse_range(text: str, /) -> tuple[float, float] | None:
  """`(lo, hi)` of a stored `lo,hi`; None for ''."""
  if not text:
    return None
  lo, _, hi = text.partition(',')
  return float(lo), float(hi)
