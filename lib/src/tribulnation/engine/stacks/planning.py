"""Planning a stack: the steps from live tasks to desired ones, in dependency order.

The engine checks only what it knows itself (`stacks.checks`). The token binds
a confirmation to exactly the plan that was shown. It is keyed with a secret the
process makes at start, so seeing a plan is not enough to compute its token.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import partial
import hashlib
import hmac
import json
import secrets

from typing_extensions import Any, Literal

from tribulnation.engine.process import ControlError, TaskInfo
from tribulnation.engine.runtime.graph import resolve_targets
from tribulnation.engine.runtime.task import Target

from .checks import (
  Findings,
  Processes,
  Wanted,
  as_json,
  check_desired,
  check_requirements,
)
from .model import DesiredTask, ParamChange, Plan, PlanStep, StackSpec, task_key


@dataclass(frozen=True, kw_only=True)
class Draft:
  """A plan before its token: steps, findings and the desired tasks."""

  steps: tuple[PlanStep, ...]
  findings: Findings
  desired: tuple[DesiredTask, ...]
  """Desired tasks after the change, normalized where they checked out; empty
  for a delete or a pause."""


def draft(
  spec: StackSpec,
  *,
  previous: StackSpec | None,
  processes: Processes,
  live: Sequence[TaskInfo],
  members: Mapping[str, str],
  delete: bool = False,
  findings: Findings | None = None,
) -> Draft:
  """The steps that make live tasks match `spec`, and the engine's findings about them.

  Args:
    spec: The desired stack; for a delete, the stack being removed.
    previous: The stack as stored, if it exists: its tasks that `spec` drops
      are stopped.
    processes: Registered processes by name.
    live: Every task the runtime knows.
    members: The stack of every managed task, by `process/id`.
    delete: Plan the stack's removal: stop every active task of it.
    findings: Findings made before the draft (a class stack's expansion), kept first.
  """
  desired_spec = StackSpec(name=spec.name) if delete else spec
  findings = Findings() if findings is None else findings
  wanted, desired = check_desired(
    desired_spec, findings, processes=processes, members=members
  )
  infos = {task_key(info.process, info.id): info for info in live}
  active = {
    key: info for key, info in infos.items() if info.status not in ('stopped', 'error')
  }
  live_targets = resolve_live(active, processes)

  dropped = [] if previous is None else [t.key for t in previous.tasks]
  if delete:
    dropped += [t.key for t in spec.tasks]
  listed = {task.key for task in desired}
  stopping = [
    key for key in dict.fromkeys(dropped) if key in active and key not in listed
  ]

  layers = start_layers(wanted)
  steps = stop_steps(stopping, active, live_targets, findings)
  for key in sorted(wanted, key=lambda k: (layers[k], k)):
    want = wanted[key]
    info = active.get(key)
    if info is not None and info.status == 'stopping':
      message = f'{key} is stopping; plan again once it has stopped'
      findings.error('stopping', message, key=key)
    params = want.task.params
    step = partial(
      PlanStep,
      process=want.task.process,
      id=want.task.id,
      key=key,
      layer=layers[key],
      params=params,
    )
    if info is None:
      steps.append(step(action='create'))
    elif info.params == want.params:
      adopt = members.get(key) != spec.name
      steps.append(
        step(action='unchanged', live_params=as_json(info.params), adopt=adopt)
      )
    else:
      before = as_json(info.params)
      steps.append(
        step(
          action='restart',
          live_params=before,
          diff=diff(before, params),
          disrupts=requirers(key, active, live_targets),
        )
      )
    if info is None or info.params != want.params:
      check_requirements(
        want,
        findings,
        wanted=wanted,
        active=active,
        stopping=set(stopping),
        processes=processes,
        members=members,
      )
  return Draft(steps=tuple(steps), findings=findings, desired=tuple(desired))


def stop_steps(
  stopping: Sequence[str],
  active: Mapping[str, TaskInfo],
  targets: Mapping[str, Mapping[str, Target]],
  findings: Findings,
) -> list[PlanStep]:
  """Stop steps for `stopping`, dependents first; warns in `findings` of cascades beyond them."""
  steps: list[PlanStep] = []
  for key in stop_order(stopping, targets):
    info = active[key]
    disrupts = requirers(key, active, targets)
    steps.append(
      PlanStep(
        action='stop',
        process=info.process,
        id=info.id,
        key=key,
        layer=-1,
        live_params=as_json(info.params),
        disrupts=disrupts,
      )
    )
    if cascades := [k for k in disrupts if k not in stopping]:
      message = f'stopping {key} also stops {", ".join(cascades)}, which require it'
      findings.warn('stop-cascades', message, key=key, stops=cascades)
  return steps


def resolve_live(
  active: Mapping[str, TaskInfo], processes: Processes
) -> dict[str, dict[str, Target]]:
  """The resolved requirements of every active task whose process is registered."""
  resolved: dict[str, dict[str, Target]] = {}
  for key, info in active.items():
    if (cls := processes.get(info.process)) is not None:
      try:
        resolved[key] = resolve_targets(cls, info.id, info.params)
      except (TypeError, ValueError, AttributeError, KeyError, ControlError):
        resolved[key] = {}
  return resolved


def requirers(
  key: str,
  active: Mapping[str, TaskInfo],
  targets: Mapping[str, Mapping[str, Target]],
) -> tuple[str, ...]:
  """Active tasks that hard-require `key`, directly or transitively, sorted."""
  found: set[str] = set()
  frontier = [key]
  while frontier:
    required = frontier.pop()
    for dependent, resolved in targets.items():
      if (
        dependent in active
        and dependent != key
        and dependent not in found
        and any(
          task_key(*t.key) == required and not t.requirement.optional
          for t in resolved.values()
        )
      ):
        found.add(dependent)
        frontier.append(dependent)
  return tuple(sorted(found))


def start_layers(wanted: Mapping[str, Wanted]) -> dict[str, int]:
  """Each desired task's layer: 0 without desired requirements, else one past theirs."""
  layers: dict[str, int] = {}

  def layer(key: str) -> int:
    """The layer of `key`, computing those of its requirements first."""
    if key not in layers:
      deps = [task_key(*t.key) for t in wanted[key].targets.values()]
      layers[key] = 1 + max(
        (layer(d) for d in deps if d in wanted and d != key), default=-1
      )
    return layers[key]

  for key in wanted:
    layer(key)
  return layers


def stop_order(
  stopping: Sequence[str], targets: Mapping[str, Mapping[str, Target]]
) -> list[str]:
  """`stopping`, dependents before what they require."""
  remaining = list(stopping)
  ordered: list[str] = []
  while remaining:
    required = {
      task_key(*t.key) for key in remaining for t in targets.get(key, {}).values()
    }
    layer = [key for key in remaining if key not in required] or remaining
    ordered += sorted(layer)
    remaining = [key for key in remaining if key not in layer]
  return ordered


def diff(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, ParamChange]:
  """The fields whose JSON values differ, by name."""
  return {
    name: ParamChange(before=before.get(name), after=after.get(name))
    for name in sorted(set(before) | set(after))
    if before.get(name) != after.get(name)
  }


def plan_token(draft: Draft, spec: StackSpec, *, delete: bool, pause: bool) -> str:
  """Hash of what a confirmation agrees to: the desired state (with a class
  stack's kind and params as sent), the steps (with the live params and
  dependents they were computed from) and each finding's id (not its message,
  which may carry live numbers)."""
  content = {
    'stack': spec.name,
    'delete': delete,
    'pause': pause,
    'owner': spec.owner,
    'labels': spec.labels,
    'description': spec.description,
    'kind': spec.kind,
    'params': spec.params,
    'desired': [[t.process, t.id, t.params] for t in draft.desired],
    'steps': [
      [s.action, s.key, s.layer, s.params, s.live_params, list(s.disrupts), s.adopt]
      for s in draft.steps
    ],
    'errors': sorted(f.id for f in draft.findings.errors),
    'warnings': sorted(f.id for f in draft.findings.warnings),
  }
  return token_of(content)


TOKEN_KEY = secrets.token_bytes(32)
"""Keys `token_of`, random per process: only the engine can make a token, and one
made before a restart no longer matches (the caller gets the new plan, as for
any change)."""


def token_of(content: object, /) -> str:
  """A confirmation token: an HMAC-SHA256 of `content`'s canonical JSON."""
  text = json.dumps(content, sort_keys=True, default=str, separators=(',', ':'))
  return hmac.new(TOKEN_KEY, text.encode(), hashlib.sha256).hexdigest()[:32]


def same_token(token: str, confirm: str, /) -> bool:
  """Whether `confirm` is `token`, compared in constant time."""
  return hmac.compare_digest(token, confirm)


def finish(
  draft: Draft, spec: StackSpec, *, delete: bool = False, pause: bool = False
) -> Plan:
  """The plan: the draft's steps and findings, and its token."""
  return Plan(
    stack=spec.name,
    token=plan_token(draft, spec, delete=delete, pause=pause),
    steps=draft.steps,
    errors=tuple(draft.findings.errors),
    warnings=tuple(draft.findings.warnings),
    delete=delete,
    pause=pause,
  )


class PlanRejected(Exception):
  """A confirmed plan can't be applied: it changed since, or it is blocked."""

  def __init__(self, plan: Plan, reason: Literal['changed', 'blocked']):
    self.plan = plan
    """The plan as it is now."""
    self.reason = reason
    message = (
      'the plan changed since it was confirmed'
      if reason == 'changed'
      else 'the plan is blocked by errors'
    )
    super().__init__(message)


def confirmed(plan: Plan, confirm: str | None, /):
  """Raise `PlanRejected` unless `plan` has token `confirm` (any, if `None`) and
  nothing blocks it."""
  if confirm is not None and not same_token(plan.token, confirm):
    raise PlanRejected(plan, 'changed')
  if plan.blocked:
    raise PlanRejected(plan, 'blocked')
