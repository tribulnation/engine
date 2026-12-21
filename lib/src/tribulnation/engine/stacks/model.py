"""Stacks: named groups of desired tasks, their plans and status.

A stack is free-form: any tasks, of any processes, under one name. The engine
plans and applies it, and keeps it matching what runs; it checks only what it
knows itself (processes, params, requirements, membership). Every value here is a plain frozen dataclass, so `pydantic.TypeAdapter` over it
is the JSON schema of the API, the store and the CLI alike.
"""

from dataclasses import dataclass, field
from datetime import datetime
import re

from typing_extensions import Any, Literal

from tribulnation.engine.process import Status

NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$')
"""Stack names: letters, digits, `.`, `_` and `-`, starting with a letter or digit."""

StepAction = Literal['create', 'restart', 'stop', 'unchanged']
"""
- `create`: start a desired task that isn't active
- `restart`: restart an active task whose params differ from the desired ones
- `stop`: stop an active task that left the stack
- `unchanged`: an active task that already matches (adopted, if it was unmanaged)
"""

StackStatus = Literal[
  'applying', 'applied', 'drifted', 'paused', 'detached', 'failed', 'deleting'
]
"""
- `applying`: a plan is being applied (also a pause's stops)
- `applied`: every desired task is active with its desired params
- `drifted`: some desired task is missing, failed or runs with other params
- `paused`: paused on purpose: every task of it was stopped, and none is
  expected to run; resuming re-applies it
- `detached`: someone took over a task of it outside the stack (a manual stop,
  a restart with other params, a start or auto-start while paused); the
  engine leaves the stack alone until it is resumed or applied again
- `failed`: an apply stopped at a failing step; re-applying continues it
- `deleting`: its tasks are being stopped before it is removed
"""

ReapplyStatus = Literal['off', 'running', 'done', 'stopped', 'failed']
"""The re-apply on start, which runs in the background while the API serves:
- `off`: `reapply_on_start` is not set
- `running`: still re-applying
- `done`: every stack was handled: re-applied, `failed` by its plan or its
  apply (with a reason), or left alone because a person changed it meanwhile
- `stopped`: `pause --all` ended it before it finished
- `failed`: it, or a stack's re-apply, raised (that stack is `failed` with
  the error as reason); the log has the traceback
"""

DriftKind = Literal['missing', 'stopped', 'failed', 'params', 'running']
"""
- `missing`: no such task, e.g. purged, or not restored after an engine restart
- `stopped`: the task finished without being asked to by the stack
- `failed`: the task ended as `error`, with no restart left
- `params`: the task runs with other params than the desired ones
- `running`: the stack is paused, yet the task runs
"""


def task_key(process: str, id: str, /) -> str:
  """Display form of a task key, `process/id`."""
  return f'{process}/{id}'


@dataclass(frozen=True, kw_only=True)
class DesiredTask:
  """A task a stack wants active, with its params."""

  process: str
  """Process name."""
  id: str
  params: dict[str, Any] = field(default_factory=dict)
  """Raw params as JSON; in a plan, normalized by the process's params model
  (defaults filled in)."""

  @property
  def key(self) -> str:
    """`process/id`."""
    return task_key(self.process, self.id)


@dataclass(frozen=True, kw_only=True)
class StackSpec:
  """What a stack wants: its tasks and who it belongs to.

  A class stack (`kind` set) is planned from its `params` by its `Stack`
  class; its `tasks` are then the ones it last expanded to.
  """

  name: str
  tasks: tuple[DesiredTask, ...] = ()
  kind: str | None = None
  """The `Stack` class it is an instance of, by its `kind`; `None` for a plain stack."""
  params: dict[str, Any] | None = None
  """A class stack's params, as sent (not normalized)."""
  owner: str | None = None
  """Free-form owner, e.g. a person or a team."""
  labels: dict[str, str] = field(default_factory=dict)
  """Free-form labels, e.g. `{"coin": "btc"}`; the engine doesn't interpret them."""
  description: str | None = None


@dataclass(frozen=True, kw_only=True)
class Finding:
  """Something the engine says about a plan: an error, which blocks applying
  it, or a warning, which doesn't."""

  id: str
  """Stable identifier of the kind of finding, e.g. `engine.invalid-params`."""
  message: str
  data: dict[str, Any] = field(default_factory=dict)
  """JSON details for UIs and agents."""
  level: Literal['error', 'warning'] = 'error'
  """In a plan, the same as the list it is in: `errors` or `warnings`."""

  @classmethod
  def error(cls, id: str, message: str, /, **data: Any) -> 'Finding':
    """An error, which blocks the plan."""
    return cls(id=id, message=message, data=data)

  @classmethod
  def warning(cls, id: str, message: str, /, **data: Any) -> 'Finding':
    """A warning, which doesn't."""
    return cls(id=id, message=message, data=data, level='warning')


@dataclass(frozen=True, kw_only=True)
class ParamChange:
  """One params field that differs: live value and desired value, as JSON."""

  before: Any
  after: Any


@dataclass(frozen=True, kw_only=True)
class PlanStep:
  """One step of a plan, on one task."""

  action: StepAction
  process: str
  id: str
  key: str
  """`process/id`."""
  layer: int
  """Dependency layer: starts run layer by layer from 0, tasks before what requires
  them; stops (layer -1) all run first, dependents before what they require."""
  params: dict[str, Any] | None = None
  """Desired params, normalized; `None` for a stop."""
  live_params: dict[str, Any] | None = None
  """Params of the active task, if any."""
  diff: dict[str, ParamChange] = field(default_factory=dict)
  """For a restart: the fields that change."""
  disrupts: tuple[str, ...] = ()
  """Active tasks that require this one: for a restart they wait until it runs
  again; for a stop they are stopped with it."""
  adopt: bool = False
  """An unchanged task that was unmanaged and joins the stack."""


@dataclass(frozen=True, kw_only=True)
class Plan:
  """The steps that make live tasks match a stack, with what the engine says about them."""

  stack: str
  token: str
  """Hash of the desired tasks, the steps (with the live params they were
  computed from) and the findings' ids: applying with it fails if any of them
  changed since."""
  steps: tuple[PlanStep, ...] = ()
  errors: tuple[Finding, ...] = ()
  """What prevents applying the plan: invalid params, unknown processes, unmet
  requirements, a task of another stack..."""
  warnings: tuple[Finding, ...] = ()
  """What to know before applying it: stops that cascade, auto-starts..."""
  delete: bool = False
  """A plan to remove the stack."""
  pause: bool = False
  """A plan to pause the stack: stop every task of it."""

  @property
  def blocked(self) -> bool:
    """Whether an error prevents applying it."""
    return bool(self.errors)

  @property
  def actions(self) -> tuple[PlanStep, ...]:
    """The steps that change something: every step but `unchanged`."""
    return tuple(step for step in self.steps if step.action != 'unchanged')


StepOutcome = Literal['done', 'failed', 'skipped']


@dataclass(frozen=True, kw_only=True)
class StepResult:
  """What applying one step did."""

  key: str
  action: StepAction
  outcome: StepOutcome
  error: str | None = None


@dataclass(frozen=True, kw_only=True)
class ApplyResult:
  """What applying a plan did: every step's outcome, in order."""

  ok: bool
  steps: tuple[StepResult, ...] = ()
  reason: str | None = None
  """Why it stopped, if it failed."""


@dataclass(frozen=True, kw_only=True)
class Drift:
  """How a desired task differs from what runs."""

  key: str
  kind: DriftKind
  message: str
  diff: dict[str, ParamChange] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class LiveTask:
  """A task as it is now."""

  process: str
  id: str
  params: dict[str, Any]
  """Params as JSON."""
  status: Status
  stack: str | None = None
  """The stack it belongs to; `None` if unmanaged."""

  @property
  def key(self) -> str:
    """`process/id`."""
    return task_key(self.process, self.id)

  @property
  def active(self) -> bool:
    """Whether it hasn't finished."""
    return self.status not in ('stopped', 'error')


@dataclass(frozen=True, kw_only=True)
class StackState:
  """A stack as the API shows it: what it wants, how it stands and what runs."""

  spec: StackSpec
  status: StackStatus
  reason: str | None = None
  """Why it is `paused`, `detached` or `failed`, e.g. `maker/btc stopped by marcel`."""
  drift: tuple[Drift, ...] = ()
  live: tuple[LiveTask, ...] = ()
  """Its tasks as they are now, those that exist."""
  updated_at: datetime | None = None
  applied_at: datetime | None = None
  applied_by: str | None = None


@dataclass(frozen=True, kw_only=True)
class AuditEntry:
  """One write to a stack, with who made it and what it did."""

  stack: str
  ts: datetime
  actor: str
  action: Literal['apply', 'delete', 'pause', 'resume', 'reapply', 'detach']
  """`detach`: a task was taken over outside the stack (no plan). A `pause`
  without a plan is from an engine whose pause kept tasks running."""
  plan: Plan | None = None
  result: ApplyResult | None = None
  note: str | None = None
