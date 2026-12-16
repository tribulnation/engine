"""Plug-in metrics read from process classes: their graph nodes (`MetricDecl`) and `tn engine check`'s C016, W012 and W013."""

from typing_extensions import Any, Mapping, cast
from pathlib import Path

from tribulnation.engine.metrics.decl import MAX_TEXT, Metric, problems
from tribulnation.engine.metrics.std import FEEDER_KEYS
from tribulnation.engine.process import Process

from .source import class_source, relative_file
from .wire import BandsDecl, DiagramDecl, Diagnostic, ExplainDecl, ExtraDecl, MetricDecl


def metric_doc(metric: Metric, /) -> str | None:
  """The docstring under a metric's class attribute."""
  if metric.declared is None:
    return None
  attribute = class_source(metric.declared).attributes.get(metric.name)
  return None if attribute is None else attribute.doc


def metric_line(metric: Metric, /) -> int:
  return (
    0
    if metric.declared is None
    else class_source(metric.declared).attribute_line(metric.name)
  )


def metric_node(metric: Metric, /) -> MetricDecl:
  """The declaration of one plug-in metric; `explain.text` falls back to its docstring."""
  explain = metric.explain
  diagram = None if explain is None else explain.diagram
  data = metric.definition()
  return MetricDecl(
    name=metric.name,
    id=metric.id,
    line=metric_line(metric),
    kind=metric.kind,
    unit=metric.unit,
    labels=list(metric.labels),
    extra=None
    if metric.extra_name is None
    else ExtraDecl(name=metric.extra_name, values=sorted(metric.extra_values)),
    explain=ExplainDecl(
      text=(explain and explain.text) or metric_doc(metric),
      formula=None if explain is None else explain.formula,
      example=None if explain is None else explain.example,
      diagram=None
      if diagram is None
      else DiagramDecl(template=diagram.template, bindings=dict(diagram.bindings)),
    ),
    bands=None if metric.bands is None else cast(BandsDecl, metric.bands.data()),
    range=list(map(float, metric.range)) if isinstance(metric.range, tuple) else None,
    every=data['every'],
    per_instance=data['per_instance'],
    def_hash=metric.def_hash,
  )


def metric_findings(
  classes: list[type[Process[Any]]], root: Path, /
) -> list[Diagnostic]:
  """`C016` (a metric declaration is invalid, or clashes with another member) and `W012` (no explanation)."""
  found: list[Diagnostic] = []
  for cls in classes:
    members = cls.members
    taken = {*members.states, *members.streams, *members.rpcs, *members.requirements}
    for name, metric in members.metrics.items():
      if metric.owner is not cls:
        continue
      file = class_source(cls).file
      line = metric_line(metric)
      shown = f'{relative_file(file, root) or file or cls.__module__}:{line}'

      def report(severity: Any, code: str, message: str):
        found.append(
          Diagnostic(
            shown,
            severity,
            code,
            f'{cls.__name__}.{name}: {message}',
            file=file,
            line=line or None,
          )
        )

      text = (metric.explain and metric.explain.text) or metric_doc(metric)
      if (problem := problems(metric)) is not None:
        report('error', 'C016', problem)
      elif name in taken:
        report('error', 'C016', 'the name is also a State, Stream, RPC or requirement')
      elif text is not None and len(text) > MAX_TEXT:
        report(
          'error', 'C016', f'explanation is {len(text)} characters; at most {MAX_TEXT}'
        )
      elif text is None or metric.explain is None or metric.explain.example is None:
        report(
          'warning',
          'W012',
          'give a docstring and explain=Explain(example=...), so the Metrics page can '
          'say what it measures and show a value before there is data',
        )
  return found


def double_feeders(
  active: 'Mapping[tuple[str, str], Any]', path: Path, /
) -> list[Diagnostic]:
  """`W013`: two tasks of one std feeder class cover the same account, pool or market.

  Args:
    active: Configured and auto-started tasks (`ConfigCheck.active`): `(process, id)` -> `Active`.
  """
  groups: dict[tuple[str, str], list[str]] = {}
  for (process, id), task in active.items():
    read = FEEDER_KEYS.get(task.process.__name__)
    if read is None:
      continue
    try:
      key = read(id, task.params)
    except Exception:
      continue
    if key:
      groups.setdefault((task.process.__name__, key), []).append(f'{process}/{id}')
  return [
    Diagnostic(
      f'{path.name}: {feeder} {key}',
      'warning',
      'W013',
      f'{len(tasks)} {feeder} tasks cover {key} ({", ".join(sorted(tasks))}): '
      'its std metrics are fed twice',
      file=path,
    )
    for (feeder, key), tasks in sorted(groups.items())
    if len(tasks) > 1
  ]
