"""The engine's own checks of a plan: processes, params, ids, requirements, membership.

Each failure is an error, which blocks the plan: applying would fail, or
break the one-stack-per-task rule. What applying would also do (auto-starts,
requirements in other stacks) is a warning.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
import json

import pydantic
from typing_extensions import Any

from tribulnation.engine.process import (
  BaseParams,
  ControlError,
  Process,
  TaskIdMismatch,
  TaskInfo,
  validate_params,
)
from tribulnation.engine.runtime.graph import default_params, resolve_targets
from tribulnation.engine.runtime.task import Target

from .model import DesiredTask, Finding, StackSpec, task_key

Processes = Mapping[str, type[Process[Any]]]


@dataclass(frozen=True, kw_only=True)
class Wanted:
  """A desired task that checked out: its process, params model and targets."""

  task: DesiredTask
  process: type[Process[Any]]
  params: BaseParams
  targets: dict[str, Target]


@dataclass(eq=False)
class Findings:
  """A plan's errors and warnings, as they are found."""

  errors: list[Finding] = field(default_factory=list)
  warnings: list[Finding] = field(default_factory=list)

  def add(self, finding: Finding, /):
    """Add a finding to `errors` or `warnings`, by its `level`."""
    (self.warnings if finding.level == 'warning' else self.errors).append(finding)

  def error(self, id: str, message: str, **data: Any):
    """Add an error `engine.<id>`, which blocks the plan."""
    self.add(Finding.error(f'engine.{id}', message, **data))

  def warn(self, id: str, message: str, **data: Any):
    """Add a warning `engine.<id>`, which doesn't."""
    self.add(Finding.warning(f'engine.{id}', message, **data))

  def invalid(self, id: str, label: str, exc: pydantic.ValidationError, **data: Any):
    """Add an error `engine.<id>` for params that don't validate, with pydantic's errors."""
    errors = exc.errors(include_url=False, include_context=False)
    message = f'{label}: invalid params: {exc.error_count()} error(s)'
    self.error(id, message, **data, errors=json_safe(errors))


def as_json(params: BaseParams, /) -> dict[str, Any]:
  """Params as a JSON object."""
  return params.model_dump(mode='json')


def check_desired(
  spec: StackSpec,
  findings: Findings,
  *,
  processes: Processes,
  members: Mapping[str, str],
) -> tuple[dict[str, Wanted], list[DesiredTask]]:
  """Check every desired task: process, params, id, requirements and stack;
  add an error to `findings` for each that doesn't check out.

  Returns:
    The tasks that checked out by key, and every desired task (normalized when
    it checked out).
  """
  wanted: dict[str, Wanted] = {}
  desired: list[DesiredTask] = []
  seen: set[str] = set()
  for task in spec.tasks:
    key = task.key
    if key in seen:
      findings.error('duplicate-task', f'{key} is listed twice', key=key)
      continue
    seen.add(key)
    if (owner := members.get(key)) is not None and owner != spec.name:
      message = f'{key} belongs to stack {owner!r}; a task belongs to at most one stack'
      findings.error('other-stack', message, key=key, stack=owner)
    if (cls := processes.get(task.process)) is None:
      message = f'{key}: no process named {task.process!r} is registered'
      findings.error('unknown-process', message, key=key)
      desired.append(task)
      continue
    try:
      params = validate_params(cls, task.params)
      targets = resolve_targets(cls, task.id, params)
    except pydantic.ValidationError as exc:
      findings.invalid('invalid-params', key, exc, key=key)
      desired.append(task)
      continue
    except TaskIdMismatch as exc:
      findings.error('task-id', str(exc), key=key, expected=exc.expected)
      desired.append(task)
      continue
    except (TypeError, ValueError, AttributeError, KeyError, ControlError) as exc:
      message = f'{key}: requirements failed to resolve: {exc}'
      findings.error('requirements', message, key=key)
      desired.append(task)
      continue
    normalized = DesiredTask(process=task.process, id=task.id, params=as_json(params))
    wanted[key] = Wanted(task=normalized, process=cls, params=params, targets=targets)
    desired.append(normalized)
  return wanted, desired


def check_requirements(
  want: Wanted,
  findings: Findings,
  *,
  wanted: Mapping[str, Wanted],
  active: Mapping[str, TaskInfo],
  stopping: set[str],
  processes: Processes,
  members: Mapping[str, str],
) -> None:
  """Whether a task the plan starts can have its requirements met, as the runtime
  will check; what can't is an error in `findings`, auto-starts are warnings.

  `members` is the stack of every managed task: a stopped target in another
  stack isn't left to auto-start, which would run it outside that stack.
  """
  key = want.task.key
  for requirement, target_key, requested in want.targets.values():
    target = task_key(*target_key)
    if target in wanted:
      if requested is not None and requested != wanted[target].params:
        message = f'{key} requires {target} with other params than the stack gives it'
        findings.error('params-conflict', message, key=key, target=target)
    elif target in stopping:
      if not requirement.optional:
        message = f'{key} requires {target}, which the plan stops'
        findings.error('requires-stopped', message, key=key, target=target)
    elif (info := active.get(target)) is not None:
      if requested is not None and requested != info.params:
        message = f'{key} requires {target} with other params than it runs with'
        findings.error('params-conflict', message, key=key, target=target)
    else:
      cls = processes.get(target_key.process, requirement.target)
      startable = requested is not None or default_params(cls) is not None
      if not startable and not requirement.optional:
        message = (
          f"{key} requires {target}, which isn't running and can't be auto-started"
        )
        findings.error('unmet-dependency', message, key=key, target=target)
      elif startable and (other := members.get(target)) is not None:
        message = (
          f"{key} requires {target}, which belongs to stack {other} and isn't"
          f' running; apply or resume {other} first'
        )
        findings.warn(
          'requires-other-stack', message, key=key, target=target, stack=other
        )
      elif startable:
        how = ', optionally' if requirement.optional else ''
        message = f'{target} will be auto-started for {key}{how}; it stays unmanaged'
        findings.warn(
          'auto-start', message, key=key, target=target, optional=requirement.optional
        )


def json_safe(value: Any) -> Any:
  """`value` with anything JSON can't hold turned into text."""
  return json.loads(json.dumps(value, default=str))
