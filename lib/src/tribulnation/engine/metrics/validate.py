"""Declaration rules of metrics, their def_hash and band math."""

from typing_extensions import TYPE_CHECKING, Literal, get_args, get_origin
import hashlib
import json
import math
import re

if TYPE_CHECKING:
  from .decl import Metric

UNITS = frozenset({'s', 'bps', 'quote', 'ratio', 'count', 'bytes', 'units', 'bool'})
LABELS = ('account', 'venue', 'market')
STATS: dict[str, frozenset[str]] = {
  'counter': frozenset({'rate', 'last'}),
  'gauge': frozenset({'last', 'mean', 'max'}),
  'histogram': frozenset({'mean', 'max', 'p50', 'p90', 'p99'}),
}
"""Valid `Bands.on` per kind; a counter's `last` is its window total."""
NAME = re.compile(r'[a-z][a-z0-9_.]*\Z')
EXTRA = re.compile(r'[a-z][a-z0-9_]*\Z')
MAX_TEXT = 400
RESERVED = frozenset({*LABELS, 'task', 'process', 'host', 'quote'})
"""Names an `extra` label may not take."""


class MetricError(ValueError):
  """A metric declaration is invalid (name, unit, labels, range, bands, explanation) or clashes with another member."""


def finite(value: object) -> bool:
  return (
    isinstance(value, (int, float))
    and not isinstance(value, bool)
    and math.isfinite(value)
  )


def band(
  value: float,
  warn: float | None,
  bad: float | None,
  worse: str,
  absolute: bool = False,
) -> Literal['ok', 'warn', 'bad']:
  """The band of a value; `absolute` compares |value|; a None threshold is skipped."""
  if absolute:
    value = abs(value)
  sign = 1 if worse == 'higher' else -1
  if bad is not None and sign * (value - bad) >= 0:
    return 'bad'
  if warn is not None and sign * (value - warn) >= 0:
    return 'warn'
  return 'ok'


def def_hash(metric: 'Metric', /) -> str:
  """What makes stored windows comparable: kind, unit and buckets (static declaration only)."""
  spec: list[object] = [metric.kind, metric.unit]
  if metric.kind == 'histogram':
    span = metric.range
    if span is None:
      spec.append('log')
    elif callable(span):
      spec.append(['per-instance', 60])
    else:
      try:
        spec.append([*map(float, span), 60])
      except Exception:
        spec.append(repr(span))
  return hashlib.sha1(json.dumps(spec).encode()).hexdigest()[:12]


def check(metric: 'Metric', /):
  """Rule 2.6, raising `MetricError` on the first mistake."""
  where = metric.id or type(metric).__name__
  problem = problems(metric)
  if problem is not None:
    raise MetricError(f'metric {where}: {problem}')


def problems(metric: 'Metric', /) -> str | None:
  """The first thing wrong with a declaration, or None."""
  if not NAME.match(metric.name):
    return f'name {metric.name!r} must match [a-z][a-z0-9_.]*'
  if metric.unit not in UNITS:
    return f'unit {metric.unit!r} must be one of {sorted(UNITS)}'
  if len(set(metric.labels)) != len(metric.labels):
    return f'labels {metric.labels} repeat'
  for label in metric.labels:
    if label not in LABELS:
      return f'label {label!r} must be one of {list(LABELS)} (the task is implicit)'
  if (problem := extra_problem(metric)) is not None:
    return problem
  if (problem := range_problem(metric)) is not None:
    return problem
  every = metric.every
  if every is not None and not callable(every) and not (finite(every) and every > 0):
    return f'every {every!r} must be positive seconds or a function of params'
  if not (isinstance(metric.cap, int) and metric.cap > 0):
    return f'cap {metric.cap!r} must be a positive int'
  if metric.explain is not None:
    explain = metric.explain
    if explain.text is not None and len(explain.text) > MAX_TEXT:
      return f'explain text is {len(explain.text)} characters; at most {MAX_TEXT}'
    if not finite(explain.example):
      return 'explain needs a numeric example'
    if explain.diagram is not None and (issue := explain.diagram.check()):
      return issue
  return bands_problem(metric)


def extra_problem(metric: 'Metric', /) -> str | None:
  extra = metric.extra
  if extra is None:
    return None
  if not (isinstance(extra, tuple) and len(extra) == 2 and isinstance(extra[0], str)):
    return "extra must be ('name', Literal[...])"
  name, values = extra
  if not EXTRA.match(name) or name in RESERVED:
    return f'extra label {name!r} must match [a-z][a-z0-9_]* and not be one of {sorted(RESERVED)}'
  if get_origin(values) is not Literal or not get_args(values):
    return f'extra {name!r} must be a Literal of its values'
  if not all(isinstance(v, str) and v for v in get_args(values)):
    return f'extra {name!r} values must be non-empty strings'
  return None


def range_problem(metric: 'Metric', /) -> str | None:
  span = metric.range
  if metric.kind != 'histogram':
    return (
      None if span is None else f'range only applies to histograms, not a {metric.kind}'
    )
  if span is None:
    if metric.unit != 's':
      return f"a histogram in {metric.unit!r} needs range=(lo, hi); only unit 's' has fixed bounds"
    return None
  if callable(span):
    return None
  try:
    lo, hi = span
  except Exception:
    return f'range {span!r} must be (lo, hi) or a function of params'
  if not (finite(lo) and finite(hi) and lo < hi):
    return f'range {span} must be finite with lo < hi'
  return None


def bands_problem(metric: 'Metric', /) -> str | None:
  bands = metric.bands
  if bands is None:
    return None
  warn, bad = bands.warn, bands.bad
  if warn is None and bad is None:
    return 'bands need warn, bad or both'
  for value in (warn, bad):
    if not (value is None or callable(value) or finite(value)):
      return 'bands warn and bad must be numbers or functions of params'
  if bands.on not in STATS[metric.kind]:
    return f'bands on {bands.on!r} is not valid for a {metric.kind}; use one of {sorted(STATS[metric.kind])}'
  if bands.worse not in ('higher', 'lower'):
    return "bands worse must be 'higher' or 'lower'"
  if not isinstance(bands.abs, bool):
    return 'bands abs must be a bool'
  if warn is None or bad is None or callable(warn) or callable(bad):
    return None
  if (bad - warn) * (1 if bands.worse == 'higher' else -1) < 0:  # type: ignore[operator]
    return f'bands bad {bad} must be past warn {warn} when {bands.worse} is worse'
  return None
