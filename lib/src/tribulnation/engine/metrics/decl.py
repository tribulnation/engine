"""Metric declarations: `Counter`, `Gauge`, `Histogram`, their explanation and bands.

`warn`, `bad`, `range` and `every` take a number or a `Callable[[Params], ...]`,
resolved once per attempt from the task's params (`Metric.resolve`).
"""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  Callable,
  ClassVar,
  Literal,
  get_args,
  overload,
)
from dataclasses import dataclass, field
import copy

from . import validate
from .diagram import Diagram, default_for
from .emit import CounterHandle, GaugeHandle, HistogramHandle, task_of
from .resolve import Resolved, resolve
from .validate import MetricError, finite

if TYPE_CHECKING:
  from tribulnation.engine.process import Process

Kind = Literal['counter', 'gauge', 'histogram']
Unit = Literal['s', 'bps', 'quote', 'ratio', 'count', 'bytes', 'units', 'bool']
Label = Literal['account', 'venue', 'market']
Stat = Literal['last', 'mean', 'max', 'rate', 'p50', 'p90', 'p99']
Scope = Literal['process', 'task']
Number = float | Callable[[Any], float]
"""A number, or a function of the task's params resolved at attempt start."""

MAX_LABEL_SETS = 64
"""Default label sets per metric per attempt."""
WIDE_LABEL_SETS = 1024
"""The cap of built-in venue and std metrics."""
MAX_TEXT = validate.MAX_TEXT

__all__ = ['MAX_TEXT', 'MetricError', 'Resolved', 'problems']
problems = validate.problems


@dataclass(frozen=True)
class Explain:
  """What a metric means: text (else the attribute docstring), formula, a worked example and a diagram."""

  text: str | None = None
  formula: str | None = None
  example: float | None = None
  """A typical value, shown when there is no data yet."""
  diagram: Diagram | None = None

  def data(self) -> dict[str, Any]:
    return {
      'text': self.text,
      'formula': self.formula,
      'example': self.example,
      'diagram': None if self.diagram is None else self.diagram.data(),
    }


@dataclass(frozen=True)
class Bands:
  """Warn and bad thresholds of one statistic; `worse` says which direction is bad, `abs` compares |value|.

  Either threshold may be left out (`Bands(on='p50', worse='lower', bad=floor)`), not both.
  """

  on: Stat
  warn: Number | None = None
  bad: Number | None = None
  worse: Literal['higher', 'lower'] = 'higher'
  abs: bool = False

  @property
  def static(self) -> bool:
    return not (callable(self.warn) or callable(self.bad))

  def state(
    self, value: float | None, warn: float | None = None, bad: float | None = None
  ) -> Literal['ok', 'warn', 'bad'] | None:
    """The band of a value against the static or the given (resolved) thresholds; None without a value."""
    warn = self.warn if warn is None else warn  # type: ignore[assignment]
    bad = self.bad if bad is None else bad  # type: ignore[assignment]
    if (
      value is None or callable(warn) or callable(bad) or (warn is None and bad is None)
    ):
      return None
    return validate.band(value, warn, bad, self.worse, self.abs)

  def data(self) -> dict[str, Any]:
    """The JSON form; a per-instance threshold is `null` here and given per series."""
    return {
      'on': self.on,
      'warn': None if callable(self.warn) else self.warn,
      'bad': None if callable(self.bad) else self.bad,
      'worse': self.worse,
      'abs': self.abs,
    }


@dataclass(eq=False)
class Metric:
  """Base of the three kinds. As an unannotated class attribute of a process, `self.<name>` is its emit handle."""

  kind: ClassVar[Kind]
  unit: Unit
  labels: tuple[Label, ...] = field(default=(), kw_only=True)
  extra: tuple[str, Any] | None = field(default=None, kw_only=True)
  """One more label: `('reason', Literal['a', 'b', 'other'])`; values outside the Literal become 'other'."""
  explain: Explain | None = field(default=None, kw_only=True)
  bands: Bands | None = field(default=None, kw_only=True)
  range: tuple[float, float] | Callable[[Any], tuple[float, float]] | None = field(
    default=None, kw_only=True
  )
  every: Number | None = field(default=None, kw_only=True)
  """Seconds between sets of a polled gauge: older than 3 x every is stale."""
  name: str = field(default='', kw_only=True)
  """Set by the class attribute's name; built-in and `std` metrics give it."""
  scope: Scope = field(default='task', kw_only=True)
  cap: int = field(default=MAX_LABEL_SETS, kw_only=True)
  """Label sets per metric per attempt; more are dropped and the series flagged 'capped'."""
  feeder: str | None = field(default=None, kw_only=True)
  """`std` only: the process class that feeds it, for "no data" reasons."""
  owner: 'type[Process[Any]] | None' = field(default=None, init=False, repr=False)
  declared: 'type[Process[Any]] | None' = field(default=None, init=False, repr=False)
  """The class whose body declares it; `owner` is a subclass for an inherited copy."""
  def_hash: str = field(default='', init=False, repr=False)
  extra_name: str | None = field(default=None, init=False, repr=False)
  extra_values: frozenset[str] = field(default=frozenset(), init=False, repr=False)
  keys: tuple[str, ...] = field(default=(), init=False, repr=False)
  """Label keys an emit passes: the labels, then the extra one."""
  static: Resolved | None = field(default=None, init=False, repr=False)
  """The resolution when nothing depends on params."""

  def __post_init__(self):
    self.labels = tuple(self.labels)
    if isinstance(self.extra, tuple) and len(self.extra) == 2:
      self.extra_name = self.extra[0]
      self.extra_values = frozenset(
        v for v in get_args(self.extra[1]) if isinstance(v, str)
      )
    extra = () if self.extra_name is None else (self.extra_name,)
    self.keys = (*self.labels, *extra)
    self.def_hash = validate.def_hash(self)
    if self.name:
      validate.check(self)
    if not self.dynamic:
      self.static = resolve(self, None)

  @property
  def dynamic(self) -> bool:
    """Whether a value depends on the task's params."""
    return (
      callable(self.range)
      or callable(self.every)
      or (self.bands is not None and not self.bands.static)
    )

  def resolve(self, params: Any) -> Resolved:
    """Bounds, thresholds and every for one attempt's params."""
    return self.static or resolve(self, params)

  @property
  def bounds(self) -> tuple[float, ...]:
    """Bucket bounds of a static histogram; a per-instance range resolves per attempt."""
    return () if self.static is None else self.static.bounds

  def __set_name__(self, owner: 'type[Process[Any]]', name: str):
    self.owner = owner
    self.declared = self.declared or owner
    self.name = name
    validate.check(self)

  @property
  def id(self) -> str:
    """Stored metric name: `name` for built-in and `std`, `<process>:<name>` for a plug-in."""
    if self.owner is None:
      return self.name
    return f'{getattr(self.owner, "name", self.owner.__name__)}:{self.name}'

  @property
  def slots(self) -> int:
    return len(self.bounds) + 1

  def handle(self, task: str | None, res: Resolved | None = None) -> Any:
    raise NotImplementedError

  def of(self, target: 'Process[Any] | str | None' = None) -> Any:
    """The emit handle for a task: a process instance (whose params resolve per-instance values), a task key, or None for process scope."""
    if self.scope == 'process':
      return self.handle('')
    if isinstance(target, str) or target is None:
      return self.handle(target)
    return self.handle(task_of(target), self.resolve(params_of(target)))

  def __get__(self, instance: 'Process[Any] | None', owner: type[Any]) -> Any:
    if instance is None:
      return self
    cache = vars(instance).setdefault('__metrics__', {})
    handle = cache.get(self.name)
    if handle is None:
      handle = self.of(instance)
      if handle.task is not None:
        cache[self.name] = handle
    return handle

  def __set__(self, instance: object, value: object):
    raise AttributeError(
      f'metric {self.name!r} is a declaration: emit through self.{self.name}, never assign it'
    )

  def definition(self, doc: str | None = None) -> dict[str, Any]:
    """The JSON definition the API serves and `metric_defs` keeps."""
    explain = self.explain or Explain()
    data = explain.data()
    data['text'] = explain.text or doc
    if data['diagram'] is None:
      fallback = default_for(self.kind, self.bands is not None)
      data['diagram'] = None if fallback is None else fallback.data()
      data['diagram_default'] = True
    bounds = self.bounds
    return {
      'id': self.id,
      'name': self.name,
      'owner': None if self.owner is None else getattr(self.owner, 'name', None),
      'kind': self.kind,
      'unit': self.unit,
      'scope': self.scope,
      'labels': list(self.labels),
      'extra': None
      if self.extra_name is None
      else {'name': self.extra_name, 'values': sorted(self.extra_values)},
      'explain': data,
      'bands': None if self.bands is None else self.bands.data(),
      'range': list(self.range) if isinstance(self.range, tuple) else None,
      'bounds': list(bounds) if bounds else None,
      'every': self.every if finite(self.every) else None,
      'per_instance': self.dynamic,
      'feeder': self.feeder,
      'def_hash': self.def_hash,
    }


def params_of(instance: object, /) -> Any:
  try:
    return getattr(instance, 'params', None)
  except Exception:
    return None


@dataclass(eq=False)
class Counter(Metric):
  """Counts events: `inc(n=1)`; shown as a rate."""

  kind: ClassVar[Kind] = 'counter'

  @overload
  def __get__(self, instance: None, owner: type[Any]) -> 'Counter': ...
  @overload
  def __get__(self, instance: 'Process[Any]', owner: type[Any]) -> CounterHandle: ...
  def __get__(self, instance: Any, owner: type[Any]) -> Any:
    return super().__get__(instance, owner)

  def handle(self, task: str | None, res: Resolved | None = None) -> CounterHandle:
    return CounterHandle(self, task, res or self.resolve(None))

  def of(self, target: 'Process[Any] | str | None' = None) -> CounterHandle:
    return super().of(target)


@dataclass(eq=False)
class Gauge(Metric):
  """A level: `set(value)`; windows keep the time-weighted mean, min, max and last."""

  kind: ClassVar[Kind] = 'gauge'

  @overload
  def __get__(self, instance: None, owner: type[Any]) -> 'Gauge': ...
  @overload
  def __get__(self, instance: 'Process[Any]', owner: type[Any]) -> GaugeHandle: ...
  def __get__(self, instance: Any, owner: type[Any]) -> Any:
    return super().__get__(instance, owner)

  def handle(self, task: str | None, res: Resolved | None = None) -> GaugeHandle:
    return GaugeHandle(self, task, res or self.resolve(None))

  def of(self, target: 'Process[Any] | str | None' = None) -> GaugeHandle:
    return super().of(target)


@dataclass(eq=False)
class Histogram(Metric):
  """A distribution: `observe(value)`, `time()`, `since(t0)`; p50/p90/p99 from merged buckets.

  `unit='s'` without `range` uses fixed log bounds; any other unit needs `range=(lo, hi)`.
  """

  kind: ClassVar[Kind] = 'histogram'

  @overload
  def __get__(self, instance: None, owner: type[Any]) -> 'Histogram': ...
  @overload
  def __get__(self, instance: 'Process[Any]', owner: type[Any]) -> HistogramHandle: ...
  def __get__(self, instance: Any, owner: type[Any]) -> Any:
    return super().__get__(instance, owner)

  def handle(self, task: str | None, res: Resolved | None = None) -> HistogramHandle:
    return HistogramHandle(self, task, res or self.resolve(None))

  def of(self, target: 'Process[Any] | str | None' = None) -> HistogramHandle:
    return super().of(target)


def param(name: str, default: float, /) -> Callable[[Any], float]:
  """A per-instance value read from a params field; `default` when the params lack it."""

  def read(params: Any) -> float:
    value = getattr(params, name, None)
    return default if value is None else float(value)

  read.__name__ = f'param_{name}'
  return read


def bind_inherited(
  process: type[Any], metrics: dict[str, Metric], clash: list[str] = [], /
):
  """Check a process class's metrics and bind inherited ones to it.

  An inherited metric is copied, so its id and definition name this process.
  `metrics` holds only the lowest definition of each name (`Members.collect`).

  Raises:
    MetricError: A metric is annotated (a `@dataclass` would turn it into a field),
      or its name is also a State, Stream, RPC or requirement in the MRO.
  """
  if clash:
    raise MetricError(
      f'{process.__name__}: {", ".join(clash)} is both a metric and a State, Stream, RPC or requirement'
    )
  for name, metric in metrics.items():
    if any(name in vars(k).get('__annotations__', {}) for k in process.__mro__):
      raise MetricError(
        f'metric {process.__name__}.{name}: declare it without an annotation '
        '(a @dataclass would turn it into a field)'
      )
    if metric.owner is not None and metric.owner is not process:
      own = vars(process).get(name, metric)
      if own is not metric:
        continue  # never shadow the class's own attribute
      metrics[name] = metric = copy.copy(metric)
      metric.__set_name__(process, name)
      setattr(process, name, metric)
