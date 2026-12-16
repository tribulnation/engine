"""Shapes of what is read from process classes: the graph JSON (`ProcessGraph` and its parts) and the findings of `tn engine check` (docs: reference/cli.md#the-graph-json, reference/cli.md#checking-a-configuration)."""

from typing_extensions import Any, Literal, NotRequired, TypedDict
from dataclasses import dataclass
from pathlib import Path


class ParamDecl(TypedDict):
  """A params field."""

  name: str
  type: str
  """Annotation text, `list[MarketSpec]`; a `TaskOf` field shows the process type, `Router`."""
  schema: dict[str, Any]
  """The field's JSON schema, `$ref`s inlined."""
  required: bool
  default: NotRequired[Any]
  """JSON value."""
  process: NotRequired[str]
  """`TaskOf` fields: the target process name."""
  doc: str | None


class RequireDecl(TypedDict):
  """A requirement and its declared uses."""

  name: str
  line: int
  process: str
  """Target process name, `order-manager`."""
  type: str
  """Target class name, `OrderManager`."""
  all: bool
  optional: bool
  colocate: bool
  when: str | None
  """The State's name, `ready`, or the predicate's source; None without `when`."""
  when_kind: Literal['state', 'predicate'] | None
  key: str
  """The key method's returned expression, or its whole body."""
  calls: list[str] | None
  """Declared RPCs, by name: the handle admits only those; None: calls aren't checked."""
  reads: list[str] | None
  """Declared States, Derived values and Streams, by name; None: reads aren't checked."""
  doc: str | None


class MemberDecl(TypedDict):
  """A Stream (and the base of a State)."""

  name: str
  line: int
  type: str
  doc: str | None


class StateDecl(MemberDecl):
  """A State or Derived value."""

  default: Any
  """JSON value, or the constructor's source (`Sizes()`); None for a Derived value."""
  ui: bool
  derived: NotRequired[bool]
  """Present and true for a Derived value."""


class ArgDecl(TypedDict):
  """An RPC argument."""

  name: str
  type: str
  keyword: bool
  """Keyword-only."""
  default: NotRequired[Any]


class RpcDecl(TypedDict):
  """An RPC signature."""

  name: str
  line: int
  args: list[ArgDecl]
  returns: str | None
  timeout: float
  doc: str | None


class SourceDecl(TypedDict):
  """A loop's wake source or a handler's source: `require.member`."""

  require: str
  member: str


class LoopDecl(TypedDict):
  """A loop."""

  name: str
  line: int
  every: float | str | None
  """Seconds, or the expression an `every` function computes: `self.params.tick`."""
  wake: list[SourceDecl]
  doc: str | None


class HandlerDecl(TypedDict):
  """A handler."""

  name: str
  source: SourceDecl
  line: int
  all: bool
  """`require_all`: called per entry."""
  kind: Literal['state', 'stream']
  queue: NotRequired[int]
  overflow: NotRequired[Literal['fail', 'latest']]
  doc: str | None


class DiagramDecl(TypedDict):
  """An explanation diagram: an engine template and its labelled parts."""

  template: str
  bindings: dict[str, str]


class ExplainDecl(TypedDict):
  """What a metric means."""

  text: str | None
  """`Explain.text`, else the attribute docstring."""
  formula: str | None
  example: float | None
  diagram: DiagramDecl | None


class BandsDecl(TypedDict):
  """Warn and bad thresholds of one statistic; a threshold set per instance (from params) is null."""

  on: Literal['last', 'mean', 'max', 'rate', 'p50', 'p90', 'p99']
  warn: float | None
  bad: float | None
  worse: Literal['higher', 'lower']
  abs: bool
  """Compare |value|."""


class ExtraDecl(TypedDict):
  """The one extra label of a metric and its declared values."""

  name: str
  values: list[str]


class MetricDecl(TypedDict):
  """A plug-in metric: a Counter, Gauge or Histogram class attribute."""

  name: str
  id: str
  """Stored metric id, `<process>:<name>`."""
  line: int
  kind: Literal['counter', 'gauge', 'histogram']
  unit: Literal['s', 'bps', 'quote', 'ratio', 'count', 'bytes', 'units', 'bool']
  labels: list[Literal['account', 'venue', 'market']]
  """The task is implicit."""
  extra: ExtraDecl | None
  explain: ExplainDecl
  bands: BandsDecl | None
  range: list[float] | None
  """`(lo, hi)` of a linear histogram; null when set per instance."""
  every: float | None
  """Seconds between sets of a polled gauge; null when absent or set per instance."""
  per_instance: bool
  """Some of warn, bad, range or every come from the task's params."""
  def_hash: str
  """Kind, unit and buckets: a new hash starts new series."""


class ProcessDecl(TypedDict):
  """One process class: a node of the process-type graph; edges are its `requires`."""

  name: str
  """Task process name, `order-manager`."""
  type: str
  file: str | None
  """Source file relative to the config's directory; None outside it (`target` locates it)."""
  line: int
  """Line of the `class` statement; 0 when the source is unavailable."""
  doc: str | None
  target: str
  """Loader target, `processes.maker:Maker`."""
  id: str | None
  """`task_id()`'s returned expression; None when not overridden."""
  restart: dict[str, Any]
  setup: str | None
  """`setup()`'s docstring; None when not overridden."""
  shutdown: str | None
  colocation: list[str]
  """Process names in this one's colocation group, itself excluded, sorted."""
  params: list[ParamDecl]
  requires: list[RequireDecl]
  states: list[StateDecl]
  """States, then Derived values."""
  streams: list[MemberDecl]
  rpcs: list[RpcDecl]
  loops: list[LoopDecl]
  handlers: list[HandlerDecl]
  metrics: list[MetricDecl]


class ProcessGraph(TypedDict):
  """Every process class of a configuration (`tn engine graph`)."""

  version: Literal[3]
  processes: list[ProcessDecl]


@dataclass(frozen=True)
class Diagnostic:
  """A finding of `tn engine check`: at a configured task, or at a place in a process's source."""

  place: str
  """`engine.sim.toml: tasks[4] maker/btc-a`, or `processes/maker.py:52`."""
  severity: Literal['error', 'warning']
  code: str
  """`C000`-`C016`, `W010`-`W014`."""
  message: str
  file: Path | None = None
  """The file it's in, absolute: the config for a task finding, the module for a source one."""
  line: int | None = None
  """1-based; None for a task finding."""
  col: int | None = None
  """1-based."""

  def __str__(self) -> str:
    return f'{self.place}: {self.severity} {self.code}: {self.message}'
