"""Dependencies between tasks: planning starts and enforcing readiness (docs: concepts/requirements.md#auto-start-and-auto-stop, concepts/requirements.md#what-holds-means)."""

from typing_extensions import AbstractSet, Any, Callable, Mapping, cast
from dataclasses import dataclass, field
from types import MappingProxyType
import logging

import pydantic

from tribulnation.engine.process import (
  BaseParams,
  BaseRequirement,
  Binding,
  ParamsConflict,
  Process,
  RequirementAll,
  TaskIdMismatch,
  UnmetDependency,
  params_model,
)

from .handle import Edge, LocalHandle
from .logging import log_in
from .task import Attempt, Key, Target, Task, key_str

logger = logging.getLogger(__name__)

Launch = tuple[type[Process[Any]], Key, BaseParams]
"""A task to auto-start: process, key, and requested or default params."""


@dataclass(frozen=True)
class KeyBinding:
  """The binding of the instance key functions get: only `self.id` resolves."""

  id: str

  def __getattr__(self, name: str) -> Any:
    raise AttributeError(
      f'key functions may only read self.params and self.id; {name!r} is not available'
    )


def resolve_targets(
  process: type[Process[Any]], id: str, params: BaseParams, /
) -> dict[str, Target]:
  """Evaluate every requirement's key function for task `id` with these params.

  Key functions must only read `self.params` and `self.id`, so they get an
  uninitialized instance with `params` set and a binding that knows only the
  id. A `require_all` declaration gives one target per id, named by
  `RequirementAll.entry`.

  Raises:
    TaskIdMismatch: if `task_id()` gives another id for these params.
    TypeError: if a key function returns something other than a str id, or an
      id and an instance of the target's params model; if a `require_all` key
      function returns something other than a set of str ids, or a mapping
      from str ids to such params.
  """
  instance = process.__new__(process)
  instance.binding = cast('Binding', KeyBinding(id))
  object.__setattr__(instance, 'params', params)
  if (expected := instance.task_id()) is not None and expected != id:
    raise TaskIdMismatch(
      f'{process.name}/{id}', process=process.__name__, expected=expected
    )
  targets: dict[str, Target] = {}
  for name, requirement in process.members.requirements.items():
    result: object = requirement.resolve(instance)
    where = f'{process.__name__}.{name}'
    if not isinstance(requirement, RequirementAll):
      targets[name] = resolve_target(requirement, result, where=where)
      continue
    if isinstance(result, Mapping):
      items = cast(Mapping[object, object], result).items()
      for target_id, requested in items:
        if requested is None:
          raise TypeError(f'{where} mapped {target_id!r} to None, not params')
        target = resolve_target(requirement, (target_id, requested), where=where)
        targets[requirement.entry(target.key.id)] = target
    elif isinstance(result, AbstractSet):
      for target_id in cast(AbstractSet[object], result):
        target = resolve_target(requirement, target_id, where=where)
        targets[requirement.entry(target.key.id)] = target
    else:
      raise TypeError(
        f'{where} returned {type(result).__name__}, not a set of ids or a mapping'
      )
  return targets


def resolve_target(
  requirement: BaseRequirement[Any, Any], result: object, /, *, where: str
) -> Target:
  """Check one key function result, an id or an id and params, and resolve it.

  Raises:
    TypeError: if it isn't a str id, or an id and an instance of the target's
      params model.
  """
  target = requirement.target
  target_id, requested = result, None
  if isinstance(result, tuple) and len(cast(tuple[object, ...], result)) == 2:
    target_id, requested = cast(tuple[object, object], result)
  if not isinstance(target_id, str):
    raise TypeError(f'{where} returned {type(target_id).__name__}, not a str id')
  model: type[BaseParams] = params_model(target)
  wanted: BaseParams | None = None
  if requested is not None:
    if not isinstance(requested, model):
      raise TypeError(
        f'{where} requested {type(requested).__name__} params for '
        f'{target.__name__}, which takes {model.__name__}'
      )
    wanted = requested
  return Target(requirement, Key(target.name, target_id), wanted)


def default_params(process: type[Process[Any]], /) -> BaseParams | None:
  """Params from defaults alone, if every field has one: the auto-start condition."""
  model: type[BaseParams] = params_model(process)
  try:
    return model.model_validate({})
  except pydantic.ValidationError:
    return None


def class_cycle(process: type[Process[Any]], /) -> list[str] | None:
  """A cycle among requirements reachable from `process`, as process names."""

  def visit(
    cls: type[Process[Any]], path: list[type[Process[Any]]]
  ) -> list[str] | None:
    for requirement in cls.members.requirements.values():
      target = requirement.target
      if target in path:
        return [p.name for p in path[path.index(target) :]] + [target.name]
      if (cycle := visit(target, path + [target])) is not None:
        return cycle
    return None

  return visit(process, [process])


def class_order(process: type[Process[Any]], /) -> list[type[Process[Any]]]:
  """`process` and every process it requires, each before the ones it requires."""
  done: list[type[Process[Any]]] = []

  def visit(cls: type[Process[Any]]):
    if cls in done:
      return
    for requirement in cls.members.requirements.values():
      visit(requirement.target)
    done.append(cls)

  visit(process)
  return done[::-1]


@dataclass(eq=False)
class Graph:
  """Requirement bookkeeping over the runtime's tasks."""

  tasks: dict[Key, Task]
  on_loss: Callable[[Edge], None]
  """Called when a bound requirement stops holding."""
  dependents: dict[Attempt, list[Edge]] = field(default_factory=dict)
  """Hard edges into each target attempt."""
  optional: dict[Key, list[Edge]] = field(default_factory=dict)
  """Optional edges by target key: they follow the key across attempts (docs: concepts/requirements.md#optional-requirements)."""

  reserved: set[Key] = field(default_factory=set)
  """Keys being restarted: planning treats them as active, so no dependent
  auto-starts one between its stop and its new start."""

  def plan(
    self,
    process: type[Process[Any]],
    root: Key,
    targets: dict[str, Target],
    /,
    *,
    skip: set[Key] | frozenset[Key] = frozenset(),
  ) -> list[Launch]:
    """The dependencies to auto-start for `root`'s targets, deepest first.

    An inactive target starts with the params its requirements ask for, or
    with its defaults. Keys of a process are planned only after every process
    that may require them, so all requests for a key are known first.

    Args:
      process: The process of `root`.
      root: The task being planned for.
      targets: Its resolved requirements.
      skip: Keys to treat as active.

    Raises:
      ParamsConflict: if a requirement asks for other params than an active
        task has, or than another requirement asks for.
      UnmetDependency: naming every missing task that can't be auto-started.
    """
    requests: dict[Key, BaseParams | None] = {}
    """Inactive keys to start, with requested params, or `None` for defaults."""
    processes: dict[Key, type[Process[Any]]] = {}
    hard: set[Key] = set()
    """Keys some chain of hard requirements from `root` reaches: only these can be unmet."""

    def request(target: Target, *, via_hard: bool = True):
      """Record what one requirement asks for, checking it against the rest."""
      requirement, key, wanted = target
      if via_hard and not requirement.optional:
        hard.add(key)
      task = self.tasks.get(key)
      if key in skip or key in self.reserved:
        return
      if task is not None and task.active:
        if wanted is not None and wanted != task.params:
          raise ParamsConflict(key_str(key), running=task.params, requested=wanted)
        return
      processes[key] = requirement.target
      if wanted is None:
        requests.setdefault(key, None)
        return
      if (earlier := requests.get(key)) is not None and earlier != wanted:
        raise ParamsConflict(key_str(key), running=earlier, requested=wanted)
      requests[key] = wanted

    for target in targets.values():
      request(target)
    launches: list[Launch] = []
    missing: list[str] = []
    for cls in class_order(process):
      for key in [k for k, c in processes.items() if c is cls]:
        params = requests[key]
        if params is None and (params := default_params(cls)) is None:
          if key in hard:
            missing.append(key_str(key))
          continue
        launches.append((cls, key, params))
        for target in resolve_targets(cls, key.id, params).values():
          request(target, via_hard=key in hard)
    if missing:
      raise UnmetDependency(key_str(root), sorted(missing))
    return launches[::-1]

  def check(self, process: type[Process[Any]], key: Key, params: BaseParams, /):
    """Raise what starting `key` with these params would, without starting anything.

    A restart calls it before it stops the task, so params that would be
    refused leave the task running.

    Raises:
      TaskIdMismatch, TypeError: as `resolve_targets`.
      ParamsConflict, UnmetDependency: as `plan`.
    """
    self.plan(process, key, resolve_targets(process, key.id, params))

  def requirers(self, key: Key, /) -> list[Task]:
    """Every active task that requires `key`, directly or transitively.

    Optional requirements don't count: an explicit stop of their target makes
    it unavailable to them, but doesn't stop them (docs: concepts/requirements.md#optional-requirements).
    """
    found: dict[Key, Task] = {}
    frontier = [key]
    while frontier:
      required = frontier.pop()
      for task in self.tasks.values():
        if (
          task.active
          and task.key != key
          and task.key not in found
          and any(
            t.key == required and not t.requirement.optional
            for t in task.targets.values()
          )
        ):
          found[task.key] = task
          frontier.append(task.key)
    return list(found.values())

  def needed(self, key: Key, /) -> bool:
    """Whether any unfinished task requires `key`."""
    return any(
      task.active and any(t.key == key for t in task.targets.values())
      for task in self.tasks.values()
      if task.key != key
    )

  def holds(self, edge: Edge, /) -> bool:
    """Whether a requirement holds: target running, same attempt, `when` true.

    An optional edge is instead evaluated against the current attempt of its
    target key, and rebound to it, so it can follow the target across restarts.
    """
    if edge.optional:
      task = self.tasks.get(edge.key)
      if task is None or task.attempt is None or task.status != 'running':
        return False
      edge.target = task.attempt
    target = edge.attempt
    if target.task.attempt is not target or target.task.status != 'running':
      return False
    try:
      return edge.ready(edge.probe)
    except Exception:
      log_in(
        edge.dependent,
        logger,
        logging.ERROR,
        'when predicate of %r raised; treating it as not holding',
        edge.name,
        exc_info=True,
      )
      return False

  def bind(self, attempt: Attempt, /) -> list[str] | None:
    """Bind every requirement if all hold now; otherwise say which don't.

    Synchronous, so the check and the binding see the same state.
    """
    edges: dict[str, Edge] = {}
    missing: list[str] = []
    for name, (requirement, key, _) in attempt.task.targets.items():
      if requirement.optional:
        continue
      task = self.tasks.get(key)
      if task is None or task.attempt is None or task.status != 'running':
        missing.append(f'{key_str(key)} is not running')
        continue
      edge = Edge(attempt, name, requirement.ready, key, task.attempt)
      if not self.holds(edge):
        missing.append(f'{key_str(key)} is not ready')
        continue
      edges[name] = edge
    if missing:
      return missing
    optional = [
      Edge(attempt, name, requirement.ready, key, None, optional=True, holds=False)
      for name, (requirement, key, _) in attempt.task.targets.items()
      if requirement.optional
    ]
    attempt.edges = edges | {edge.name: edge for edge in optional}
    attempt.groups = groups(attempt)
    for edge in edges.values():
      self.dependents.setdefault(edge.attempt, []).append(edge)
    for edge in optional:
      self.optional.setdefault(edge.key, []).append(edge)
      self.refresh(edge)
    return None

  def refresh(self, edge: Edge, /):
    """Reevaluate an optional edge: lose or restore it, without stopping its dependent."""
    available = self.holds(edge)
    if edge.holds and not available:
      edge.lose()
      log_in(
        edge.dependent,
        logger,
        logging.INFO,
        'optional dependency unavailable: %s (%s)',
        edge.name,
        key_str(edge.key),
      )
    elif available and not edge.holds:
      edge.restore(edge.attempt)
      log_in(
        edge.dependent,
        logger,
        logging.INFO,
        'optional dependency available: %s (%s)',
        edge.name,
        key_str(edge.key),
      )

  def changed(self, key: Key, /):
    """Task `key` changed status or got a new attempt: reevaluate its optional edges."""
    for edge in list(self.optional.get(key, ())):
      self.refresh(edge)

  def updated(self, target: Attempt, /):
    """Reevaluate every requirement bound to `target`, after any change to it."""
    for edge in list(self.dependents.get(target, ())):
      if edge.holds and not self.holds(edge):
        self.lose(edge)
    self.changed(target.task.key)

  def ended(self, target: Attempt, /):
    """`target` left `running`: every requirement bound to it is lost."""
    for edge in self.dependents.pop(target, []):
      if edge.holds:
        self.lose(edge)
    for edge in list(self.optional.get(target.task.key, ())):
      if edge.holds and edge.target is target:
        edge.lose()
        log_in(
          edge.dependent,
          logger,
          logging.INFO,
          'optional dependency unavailable: %s (%s)',
          edge.name,
          key_str(edge.key),
        )

  def release(self, dependent: Attempt, /):
    """`dependent` finished cleanup: drop its edges for good."""
    for edge in dependent.edges.values():
      if edge.holds:
        edge.lose()
      index = (
        self.optional.get(edge.key)
        if edge.optional
        else (self.dependents.get(edge.target) if edge.target is not None else None)
      )
      if index is not None:
        index[:] = [e for e in index if e is not edge]

  def lose(self, edge: Edge, /):
    """Mark `edge` lost and let the runtime stop its dependent."""
    edge.lose()
    self.on_loss(edge)


def groups(attempt: Attempt, /) -> dict[str, Mapping[str, LocalHandle[Any]]]:
  """The handles of each `require_all` declaration of a bound attempt, by target id.

  Every declaration gets a mapping, empty if it required nothing; its order is
  unspecified.
  """
  found: dict[str, dict[str, LocalHandle[Any]]] = {
    name: {}
    for name, requirement in attempt.task.process.members.requirements.items()
    if isinstance(requirement, RequirementAll)
  }
  for name, (requirement, key, _) in attempt.task.targets.items():
    if isinstance(requirement, RequirementAll):
      found.setdefault(requirement.name, {})[key.id] = attempt.edges[name].handle
  return {name: MappingProxyType(handles) for name, handles in found.items()}
