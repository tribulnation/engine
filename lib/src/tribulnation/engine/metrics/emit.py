"""Emit handles: synchronous, never raise, no IO.

A handle is one metric for one task (`''` for process scope), with its
per-instance values resolved (`Resolved`). Calls give every declared label key
plus the `extra` one; a metric in unit 'quote' also takes `quote='USDT'`, the
quote currency its series carries. `bind(**labels)` prebinds them for hot
loops. Wrong keys, non-finite values or unattributed calls go to
`metrics.dropped`.
"""

from typing_extensions import TYPE_CHECKING, Any, Iterator
from contextlib import contextmanager

from .registry import registry

if TYPE_CHECKING:
  from tribulnation.engine.process import Process

  from .decl import Metric
  from .resolve import Resolved


def task_of(instance: 'Process[Any] | None', /) -> str | None:
  """A process instance's task key, `maker/btc`; None without a binding."""
  if instance is None:
    return None
  try:
    return instance.task_key
  except Exception:
    return None


class Handle:
  """One metric for one task; `bind` returns a `Bound` child."""

  __slots__ = ('metric', 'task', 'res', 'nolabels')
  nolabels: tuple[Any, ...] | None

  def __init__(self, metric: 'Metric', task: str | None, res: 'Resolved'):
    self.metric = metric
    self.task = task
    self.res = res
    plain = not metric.keys and metric.unit != 'quote'
    self.nolabels = (task, metric, ()) if task is not None and plain else None
    """The key of a call without labels, when that is valid."""

  def key(self, labels: dict[str, Any]) -> tuple[Any, ...] | None:
    """The registry key for these labels; None (dropped) on a wrong key set, an unknown extra value or no task.

    Never raises: any error, e.g. an unhashable label value, is a drop.
    """
    try:
      return self.build(labels)
    except Exception as exc:
      registry.drop(self.metric, f'labels: {type(exc).__name__}: {exc}')
      return None

  def build(self, labels: dict[str, Any]) -> tuple[Any, ...] | None:
    metric = self.metric
    if self.task is None:
      registry.drop(metric, 'unattributed: no task (fresh contextvars.Context?)')
      return None
    quote = labels.pop('quote', None) if metric.unit == 'quote' else None
    names = metric.keys
    if len(labels) != len(names) or any(n not in labels for n in names):
      registry.drop(metric, f'label keys {sorted(labels)} != declared {list(names)}')
      return None
    values = [labels[n] for n in names]
    hash(tuple(values))  # an unhashable value raises here, inside key()
    if metric.extra_name is not None and values[-1] not in metric.extra_values:
      if 'other' not in metric.extra_values:
        registry.drop(metric, f'{metric.extra_name}={values[-1]!r} is not declared')
        return None
      values[-1] = 'other'
    if metric.unit == 'quote':
      values.append('' if quote is None else str(quote))
    return (self.task, metric, tuple(values))


class Bound:
  """A handle with its labels fixed: one dict lookup and some arithmetic per call."""

  __slots__ = ('metric', 'key', 'res')

  def __init__(self, metric: 'Metric', key: tuple[Any, ...] | None, res: 'Resolved'):
    self.metric = metric
    self.key = key
    self.res = res


class CounterHandle(Handle):
  __slots__ = ()

  def inc(self, n: float = 1, /, **labels: Any):
    """Count `n` events."""
    key = (not labels and self.nolabels) or self.key(labels)
    if key is not None:
      registry.count(key, self.metric, n, self.res)

  def bind(self, **labels: Any) -> 'BoundCounter':
    return BoundCounter(self.metric, self.key(labels), self.res)


class BoundCounter(Bound):
  __slots__ = ()

  def inc(self, n: float = 1, /):
    if self.key is not None:
      registry.count(self.key, self.metric, n, self.res)


class GaugeHandle(Handle):
  __slots__ = ()

  def set(self, value: float, /, **labels: Any):
    """Set the level; it holds until the next set or the attempt's end."""
    key = (not labels and self.nolabels) or self.key(labels)
    if key is not None:
      registry.gauge(key, self.metric, value, self.res)

  def bind(self, **labels: Any) -> 'BoundGauge':
    return BoundGauge(self.metric, self.key(labels), self.res)


class BoundGauge(Bound):
  __slots__ = ()

  def set(self, value: float, /):
    if self.key is not None:
      registry.gauge(self.key, self.metric, value, self.res)


class HistogramHandle(Handle):
  __slots__ = ()

  def observe(self, value: float, /, **labels: Any):
    """Count one value."""
    key = (not labels and self.nolabels) or self.key(labels)
    if key is not None:
      registry.observe(key, self.metric, value, self.res)

  def since(self, t0: float, /, **labels: Any):
    """Observe the seconds since `t0`, a `registry.clock.mono()` reading."""
    self.observe(registry.clock.mono() - t0, **labels)

  @contextmanager
  def time(self, **labels: Any) -> Iterator[None]:
    """Observe how long the body takes, in seconds."""
    t0 = registry.clock.mono()
    try:
      yield
    finally:
      self.observe(registry.clock.mono() - t0, **labels)

  def bind(self, **labels: Any) -> 'BoundHistogram':
    return BoundHistogram(self.metric, self.key(labels), self.res)


class BoundHistogram(Bound):
  __slots__ = ()

  def observe(self, value: float, /):
    if self.key is not None:
      registry.observe(self.key, self.metric, value, self.res)

  def since(self, t0: float, /):
    self.observe(registry.clock.mono() - t0)

  @contextmanager
  def time(self) -> Iterator[None]:
    t0 = registry.clock.mono()
    try:
      yield
    finally:
      self.observe(registry.clock.mono() - t0)
