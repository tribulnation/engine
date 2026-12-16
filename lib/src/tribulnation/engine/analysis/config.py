"""The checks of an `engine.toml`'s tasks against the process classes, as the runtime plans their starts: C001-C012, C015, W010 (docs: reference/cli.md#checking-a-configuration)."""

from typing_extensions import (
  Annotated,
  Any,
  Mapping,
  AbstractSet,
  Union,
  cast,
  get_args,
  get_origin,
)
from dataclasses import dataclass, field
from pathlib import Path
from types import UnionType

import pydantic

from tribulnation.engine.config import TaskConfig
from tribulnation.engine.manager.markets import MarketSpec
from tribulnation.engine.process import (
  BaseParams,
  BaseRequirement,
  Binding,
  Process,
  RequirementAll,
  TaskOf,
  params_model,
)
from tribulnation.engine.process.loops import every_seconds
from tribulnation.engine.runtime.graph import KeyBinding, default_params, resolve_target

from .wire import Diagnostic

TaskKey = tuple[str, str]
"""`(process name, task id)`."""


@dataclass
class Active:
  """A task the configuration starts, directly or as a requirement's auto-start."""

  process: type[Process[Any]]
  params: BaseParams
  index: int
  """Index of the configured task that starts it (itself, or the one whose start auto-starts it)."""
  auto: bool


@dataclass
class ConfigCheck:
  """Checks of one configuration's tasks in order, as the manager starts them."""

  path: Path
  tasks: list[TaskConfig]
  processes: dict[str, type[Process[Any]]]
  found: list[Diagnostic] = field(default_factory=list)
  active: dict[TaskKey, Active] = field(default_factory=dict)

  def report(self, index: int, code: str, message: str, *, severity: str = 'error'):
    """Record a finding at a configured task."""
    task = self.tasks[index]
    self.found.append(
      Diagnostic(
        f'{self.path.name}: tasks[{index}] {task.process}/{task.id}',
        'warning' if severity == 'warning' else 'error',
        code,
        message,
        file=self.path,
      )
    )

  def run(self) -> list[Diagnostic]:
    """Every task finding of the configuration."""
    configured: dict[TaskKey, int] = {}
    later = {(t.process, t.id): i for i, t in reversed(list(enumerate(self.tasks)))}
    for index, task in enumerate(self.tasks):
      cls = self.processes.get(task.process)
      if cls is None:
        self.report(
          index,
          'C011',
          f'no process is named {task.process!r}: add its "<module>:<Class>" to '
          '[engine] processes, or to one that requires it',
        )
        continue
      if (params := self.validated(index, cls, task.args)) is None:
        continue
      key = (task.process, task.id)
      if key in configured:
        self.report(
          index,
          'C008',
          f'{task.process}/{task.id} is already configured at tasks[{configured[key]}]',
        )
        continue
      configured[key] = index
      if (active := self.active.get(key)) is not None and active.auto:
        self.report(
          index,
          'C009',
          f'tasks[{active.index}] already auto-starts {task.process}/{task.id}, so starting it '
          f'here fails with AlreadyRunning; move this task before tasks[{active.index}]',
        )
        continue
      expected = self.task_id(index, cls, task.id, params)
      if expected is not None and expected != task.id:
        self.report(
          index,
          'C006',
          f"{cls.__name__}.task_id() is {expected!r} for these args, so this task's id must "
          'be that (TaskIdMismatch at start); dependents key their requirements by it',
        )
      self.active[key] = Active(cls, params, index, auto=False)
      self.plan(cls, task.id, params, index=index, hard=True, later=later)
    self.check_refs()
    self.check_multipliers()
    self.check_timers()
    return self.found

  def validated(
    self, index: int, cls: type[Process[Any]], args: dict[str, object]
  ) -> BaseParams | None:
    """The task's params; C001 for unknown args (whatever the model's `extra`) and failed validation."""
    model: type[BaseParams] = params_model(cls)
    names = {n for n, f in model.model_fields.items() for n in (n, f.alias) if n}
    unknown = [a for a in args if a not in names]
    for arg in unknown:
      self.report(
        index,
        'C001',
        f'args.{arg}: {model.__name__} has no field {arg!r} (fields: {", ".join(model.model_fields)})',
      )
    try:
      params = model.model_validate(args)
    except pydantic.ValidationError as e:
      for err in e.errors(include_url=False):
        loc = err['loc']
        if err['type'] == 'extra_forbidden' and len(loc) == 1 and loc[0] in unknown:
          continue
        where = '.'.join(str(part) for part in loc) or '(args)'
        self.report(index, 'C001', f'args.{where}: {err["msg"]}')
    else:
      if not unknown:
        return params

  def task_id(
    self, index: int, cls: type[Process[Any]], id: str, params: BaseParams
  ) -> str | None:
    """What `task_id()` gives for these params; C012 if it raises or returns a non-str."""
    try:
      expected = probe(cls, id, params).task_id()
    except Exception as e:
      self.report(
        index, 'C012', f'{cls.__name__}.task_id() raised {type(e).__name__}: {e}'
      )
    else:
      if expected is None or isinstance(expected, str):
        return expected
      else:
        self.report(
          index,
          'C012',
          f'{cls.__name__}.task_id() returned {type(expected).__name__}, not a str',
        )

  def plan(
    self,
    cls: type[Process[Any]],
    id: str,
    params: BaseParams,
    *,
    index: int,
    hard: bool,
    later: dict[TaskKey, int],
  ):
    """Auto-start what a task's requirements ask for, as the runtime's planning does."""
    instance = probe(cls, id, params)
    for requirement in cls.members.requirements.values():
      targets = self.targets(index, requirement, instance)
      if targets is None:
        continue
      if isinstance(requirement, RequirementAll) and not targets:
        self.report(
          index,
          'W010',
          f'require_all {requirement.name!r} of {cls.name}/{id} returns no '
          f'{requirement.target.name} ids',
          severity='warning',
        )
      for target_id, requested in targets:
        self.request(
          cls,
          requirement,
          target_id,
          requested,
          index=index,
          hard=hard and not requirement.optional,
          later=later,
        )

  def targets(
    self, index: int, requirement: BaseRequirement[Any, Any], instance: Process[Any]
  ) -> list[tuple[str, BaseParams | None]] | None:
    """A requirement's target ids and requested params, as `resolve_targets` reads its key; C012 on failure."""
    where = f'{requirement.owner.__name__}.{requirement.name}'
    try:
      result: object = requirement.resolve(instance)
      if not isinstance(requirement, RequirementAll):
        results: list[object] = [result]
      elif isinstance(result, Mapping):
        results = list(cast(Mapping[object, object], result).items())
      elif isinstance(result, AbstractSet):
        results = list(cast(AbstractSet[object], result))
      else:
        raise TypeError(
          f'{where} returned {type(result).__name__}, not a set of ids or a mapping'
        )
      resolved = [resolve_target(requirement, r, where=where) for r in results]
    except Exception as e:
      self.report(index, 'C012', f'key method {where} raised {type(e).__name__}: {e}')
    else:
      return [(t.key.id, t.params) for t in resolved]

  def request(
    self,
    dependent: type[Process[Any]],
    requirement: BaseRequirement[Any, Any],
    target_id: str,
    requested: BaseParams | None,
    *,
    index: int,
    hard: bool,
    later: dict[TaskKey, int],
  ):
    """One requirement target: check it against what runs, or auto-start it."""
    target = requirement.target
    key = (target.name, target_id)
    name = requirement.name
    if (active := self.active.get(key)) is not None:
      if requested is not None and requested != active.params:
        code, what = (
          ('C005', f'tasks[{active.index}] auto-starts it')
          if active.auto
          else ('C004', f'it is configured at tasks[{active.index}]')
        )
        self.report(
          index,
          code,
          f'require {name!r} of {dependent.name} asks for {target.name}/{target_id} with '
          f'{as_args(requested)}, but {what} with {as_args(active.params)}',
        )
      return
    params = requested if requested is not None else default_params(target)
    if params is None:
      if hard:
        where = (
          f' (it is configured later, at tasks[{later[key]}]: move it before)'
          if key in later
          else ''
        )
        self.report(
          index,
          'C003',
          f'require {name!r} of {dependent.name} needs {target.name}/{target_id}, which is not '
          f"running and can't be auto-started: its key passes no params and {target.__name__} "
          f'has required params{where}',
        )
      return
    expected = self.task_id(index, target, target_id, params)
    if expected is not None and expected != target_id:
      self.report(
        index,
        'C007',
        f'require {name!r} auto-starts {target.name}/{target_id}, but '
        f'{target.__name__}.task_id() is {expected!r} for its params',
      )
    self.active[key] = Active(target, params, index, auto=True)
    self.plan(target, target_id, params, index=index, hard=hard, later=later)

  def check_refs(self):
    """`C002`: every `TaskOf(P)` value names a configured or auto-started `P` task."""
    for active in self.active.values():
      model = type(active.params)
      for name, info in model.model_fields.items():
        value = getattr(active.params, name)
        for target, ref in refs(info.annotation, value, tuple(info.metadata)):
          ids = sorted(i for (n, i) in self.active if n == target.name)
          if ref not in ids:
            self.report(
              active.index,
              'C002',
              f'args.{name} names {target.name} task {ref!r}, which nothing starts '
              f'({target.name} tasks: {", ".join(ids) or "none"})',
            )

  def check_multipliers(self):
    """`C010`: one market described with different multipliers by two `MarketSpec` args."""
    seen: dict[str, tuple[Any, int]] = {}
    for active in self.active.values():
      if not active.auto:
        for spec in market_specs(active.params):
          first = seen.setdefault(spec.market, (spec.multiplier, active.index))
          if first[0] != spec.multiplier:
            self.report(
              active.index,
              'C010',
              f'{spec.market} has multiplier {spec.multiplier} here but {first[0]} at '
              f'tasks[{first[1]}]; sizes would differ between processes',
            )

  def check_timers(self):
    """`C015`: a loop's `every` function raises, or gives no finite number greater than 0, for a task's params.

    The function runs on the probe instance key methods get, which has only
    `self.params` and `self.id`: a timer depends on params, and nothing else runs.
    """
    for (_, id), active in self.active.items():
      cls = active.process
      instance = probe(cls, id, active.params)
      task = f'{cls.name}/{id}: ' if active.auto else ''
      for loop in cls.members.loops.values():
        if callable(loop.every):
          try:
            value = loop.every(instance)
          except Exception as e:
            self.report(
              active.index,
              'C015',
              f'{task}{cls.__name__}.{loop.name}: every raised {type(e).__name__}: {e}',
            )
          else:
            try:
              every_seconds(instance, loop, value)
            except ValueError as e:
              self.report(active.index, 'C015', f'{task}{e}')


def probe(cls: type[Process[Any]], id: str, params: BaseParams, /) -> Process[Any]:
  """The uninitialized instance key methods and `task_id()` run on, as in `resolve_targets`."""
  instance = cls.__new__(cls)
  instance.binding = cast(Binding, KeyBinding(id))
  object.__setattr__(instance, 'params', params)
  return instance


def refs(
  annotation: Any, value: Any, metadata: tuple[Any, ...] = (), /
) -> list[tuple[type[Process[Any]], Any]]:
  """Every `(process, task id)` a params value names, walking its annotation and value together."""
  task = next((m for m in metadata if isinstance(m, TaskOf)), None)
  origin, args = get_origin(annotation), get_args(annotation)
  if value is None:
    return []
  elif task is not None:
    return [(task.process, value)]
  elif origin is Annotated:
    return refs(args[0], value, tuple(args[1:]))
  elif origin in (Union, UnionType):
    found = [r for a in args if a is not type(None) for r in refs(a, value)]
    return list(dict.fromkeys(found))
  elif isinstance(value, dict) and len(args) == 2:
    items = cast(dict[Any, Any], value).items()
    return [r for k, v in items for r in (*refs(args[0], k), *refs(args[1], v))]
  elif isinstance(value, (list, tuple, set, frozenset)) and args:
    return [r for v in cast(list[Any], value) for r in refs(args[0], v)]
  else:
    return []


def market_specs(value: Any, /) -> list[MarketSpec]:
  """Every `MarketSpec` inside a params value."""
  if isinstance(value, MarketSpec):
    return [value]
  elif isinstance(value, pydantic.BaseModel):
    return [
      s for name in type(value).model_fields for s in market_specs(getattr(value, name))
    ]
  elif isinstance(value, (list, tuple, set)):
    return [s for v in cast(list[Any], value) for s in market_specs(v)]
  elif isinstance(value, dict):
    return [s for v in cast(dict[Any, Any], value).values() for s in market_specs(v)]
  else:
    return []


def as_args(params: BaseParams, /) -> str:
  """Params as compact JSON, for messages."""
  return params.model_dump_json()
