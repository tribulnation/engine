"""JSON wire shapes of the manager's HTTP API and websocket feed."""

from datetime import datetime
from decimal import Decimal
from pathlib import Path
import json

import pydantic
from pydantic_core import to_json
from typing_extensions import Any, Literal, NotRequired, TypedDict

from tribulnation.engine.process import (
  Derived,
  Process,
  RequirementAll,
  RestartPolicy,
  Status,
  StopReason,
  TaskInfo,
  params_model,
)
from tribulnation.engine.runtime import Attempt, ControlAction, LogEntry, StateUpdate
from tribulnation.engine.runtime.control import Action
from tribulnation.engine.analysis.graph import process_node
from tribulnation.engine.analysis.wire import ProcessDecl
from tribulnation.engine.stacks.model import ReapplyStatus

from .stack_wire import StackEvent, StackRemovedEvent, StacksEvent

STATE_PREVIEW_CHARS = 2048
"""Longest State value sent as JSON; longer ones are sent as a truncated text preview."""


class StateData(TypedDict):
  """A dashboard State's current value."""

  value: Any
  """JSON value; with `truncated`, a text preview of its JSON."""
  updated_at: datetime
  truncated: bool
  """The JSON was longer than `STATE_PREVIEW_CHARS`, so `value` is a cut string."""


class TaskTarget(TypedDict):
  """A task a live task's requirement points to (docs: reference/cli.md#the-graph-json)."""

  requirement: str
  """Attribute name of the requirement on the dependent, e.g. `om`."""
  id: str
  key: str
  """`process/id` of the target."""


class TaskData(TypedDict):
  """A task's lifecycle snapshot, as `TaskInfo` with JSON params."""

  process: str
  id: str
  key: str
  """`process/id`."""
  status: Status
  params: dict[str, Any]
  attempt: int
  """Attempt number since the last explicit start, from 1."""
  start: int
  """Explicit starts of this key so far, across manager restarts; `0` if never started."""
  stop_reason: StopReason | None
  error: str | None
  traceback: str | None
  started_at: datetime | None
  stopped_at: datetime | None
  states: NotRequired[dict[str, StateData]]
  """Current dashboard States by name, empty before the first attempt; only on
  live data from the API, never stored or in feed events."""
  worker: NotRequired[int]
  """The worker the task runs on, with workers (docs: concepts/workers.md#placement); only on live data
  from the API."""
  targets: NotRequired[list[TaskTarget]]
  """Tasks its requirements point to, from its params and id; only on live data
  from the API and the feed."""


class TaskHistory(TaskData):
  """A stored task, with the number of its stored log rows."""

  log_count: int


class LogData(TypedDict):
  """One task log row; live entries on the websocket have `id` 0."""

  id: int
  ts: datetime
  start: int | None
  """Start of the task that emitted the entry; `None` for rows stored before starts were numbered."""
  attempt: int | None
  """Attempt that emitted the entry, `0` before the first one; `None` for rows stored before attempts were recorded."""
  level: str
  logger: str
  msg: str


class AttemptData(TypedDict):
  """One attempt of a task; `(start, attempt)` identifies it."""

  start: int
  """Explicit start the attempt belongs to, from 1."""
  attempt: int
  """Attempt number within the start, from 1."""
  started_at: datetime
  ended_at: datetime | None
  error: str | None
  traceback: str | None
  log_count: int
  """Stored log rows of this attempt."""


class RestartLimitData(TypedDict):
  """Rolling budget of automatic restarts."""

  max_restarts: int
  within: float
  """Rolling window in seconds."""


class RestartData(TypedDict):
  """A process's restart policy."""

  on: Literal['never', 'error', 'always']
  delay: float
  max_attempts: int | None
  limit: RestartLimitData | None
  backoff: float
  """Factor applied to `delay` per consecutive restart; 1 keeps it constant."""
  max_delay: float | None
  """Cap on the backed-off delay."""
  reset_after: float
  """Seconds an attempt must run for the backoff to reset."""


class RequirementData(TypedDict):
  """A requirement declared on a process."""

  name: str
  """Attribute name on the dependent."""
  process: str
  """Name of the required process."""
  all: bool
  """Declared with `Handle.require_all`: one task per id its key function returns."""


class StateMemberData(TypedDict):
  """A State or Derived value declared on a process."""

  name: str
  ui: bool
  """Shown live in the dashboard."""
  derived: bool
  """Computed from other States of the process."""


class ProcessData(TypedDict):
  """A registered process and its declared members."""

  name: str
  description: str | None
  schema: dict[str, Any]
  """JSON schema of the params model."""
  restart: RestartData
  class_name: str
  module: str
  requirements: list[RequirementData]
  states: list[StateMemberData]
  streams: list[str]
  rpcs: list[str]
  metrics: list[str]
  """Plug-in metric names; their declarations are in `declaration.metrics`."""
  declaration: ProcessDecl
  """Its node of the graph JSON, read from the class (docs: reference/cli.md#the-graph-json)."""


class HealthData(TypedDict):
  """Manager health summary."""

  status: Literal['ok']
  processes: list[str]
  tasks: int
  """Number of active tasks."""
  reapply: ReapplyStatus
  """The re-apply on start (`[daemon.stacks] reapply_on_start`, `ReapplyStatus`):
  `running` until every stack is handled, while the API already serves."""
  sim: NotRequired[bool]
  """Present (true) only on a manager over the simulated venue (`tn engine sim`),
  whose `/api/sim` routes are mounted."""


class ControlData(TypedDict):
  """One attributed control action."""

  action: Action
  key: str
  actor: str
  cause: str | None
  """For a cascaded stop, the required task whose stop caused it."""
  ts: datetime


class SnapshotEvent(TypedDict):
  """First websocket message: the full dashboard state."""

  t: Literal['snapshot']
  tasks: list[TaskData]
  processes: list[ProcessData]
  health: HealthData
  history: list[TaskHistory]


class TaskUpdateEvent(TypedDict):
  """An active task changed."""

  t: Literal['task_update']
  data: TaskData


class TaskEndEvent(TypedDict):
  """A task finished as `stopped` or `error`."""

  t: Literal['task_end']
  key: str
  data: TaskData


class LogEvent(TypedDict):
  """A live task log entry."""

  t: Literal['log']
  key: str
  entry: LogData


class ControlEvent(TypedDict):
  """An attributed control action."""

  t: Literal['control']
  data: ControlData


class StateEvent(TypedDict):
  """A dashboard State's latest value, at most one per State per throttle interval."""

  t: Literal['state']
  key: str
  start: int
  attempt: int
  name: str
  value: Any
  updated_at: datetime
  truncated: bool


class StreamEvent(TypedDict):
  """An event of a `ui` Stream, to sockets and SSE clients that asked for it; never replayed."""

  t: Literal['stream']
  key: str
  """`process/id` of the publishing task."""
  start: int
  attempt: int
  name: str
  """Attribute name of the Stream."""
  data: Any
  """The event as JSON, like a State value; with `truncated`, a text preview."""
  ts: float
  """Unix time it was published."""
  truncated: bool


class DroppedEvent(TypedDict):
  """Stream events this subscriber missed because it fell behind."""

  t: Literal['dropped']
  count: int


class PingEvent(TypedDict):
  """Keep-alive."""

  t: Literal['ping']


Event = (
  SnapshotEvent
  | TaskUpdateEvent
  | TaskEndEvent
  | LogEvent
  | ControlEvent
  | StateEvent
  | StreamEvent
  | DroppedEvent
  | PingEvent
  | StacksEvent
  | StackEvent
  | StackRemovedEvent
)


class LoadProcessReq(pydantic.BaseModel):
  """Body of `POST /api/processes`."""

  target: str
  """`<module>:<ClassName>[,...]` or `path/to/module.py:ClassName`."""


class StartTaskReq(pydantic.BaseModel):
  """Body of `POST /api/task/{process}/{id}`."""

  params: dict[str, Any] = pydantic.Field(default_factory=dict)


class RestartTaskReq(pydantic.BaseModel):
  """Body of `POST /api/task/{process}/{id}/restart`; `None` keeps the current params."""

  params: dict[str, Any] | None = None


def task_data(
  info: TaskInfo,
  *,
  start: int,
  states: dict[str, StateData] | None = None,
  worker: int | None = None,
  targets: list[TaskTarget] | None = None,
) -> TaskData:
  """Wire shape of a task snapshot, in its `start`, with its States, worker and targets if given."""
  data = TaskData(
    process=info.process,
    id=info.id,
    key=f'{info.process}/{info.id}',
    status=info.status,
    params=info.params.model_dump(mode='json'),
    attempt=info.attempt,
    start=start,
    stop_reason=info.stop_reason,
    error=info.error,
    traceback=info.traceback,
    started_at=info.started_at,
    stopped_at=info.stopped_at,
  )
  if states is not None:
    data['states'] = states
  if worker is not None:
    data['worker'] = worker
  if targets is not None:
    data['targets'] = targets
  return data


def state_value(value: Any) -> tuple[Any, bool]:
  """A State value as JSON, and whether it was cut to a text preview.

  Unknown objects inside the value become their `repr`; NaN and infinities
  become strings, since browsers reject them in JSON.
  """
  try:
    text = to_json(
      plain_decimals(value), fallback=repr, inf_nan_mode='strings'
    ).decode()
  except Exception:
    text = to_json(safe_repr(value)).decode()
  if len(text) > STATE_PREVIEW_CHARS:
    return text[:STATE_PREVIEW_CHARS] + '…', True
  return json.loads(text), False


def plain_decimals(value: Any) -> Any:
  """`value` with finite Decimals as plain-notation strings (`'59260'`, not `'5.926E+4'`), inside dicts, lists and tuples too.

  Decimals go out as strings either way; `str()` would switch to exponents.
  """
  if isinstance(value, Decimal):
    return format(value, 'f') if value.is_finite() else value
  if isinstance(value, dict):
    return {k: plain_decimals(v) for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType]
  if isinstance(value, (list, tuple)):
    return [plain_decimals(v) for v in value]  # pyright: ignore[reportUnknownVariableType]
  return value


def safe_repr(value: Any) -> str:
  """`repr(value)`, or a placeholder if it raises."""
  try:
    return repr(value)
  except Exception:
    return f'<unrepresentable {type(value).__name__}>'


def state_data(value: Any, updated_at: datetime) -> StateData:
  """Wire shape of a State's current value."""
  json_value, truncated = state_value(value)
  return StateData(value=json_value, updated_at=updated_at, truncated=truncated)


def attempt_states(attempt: Attempt) -> dict[str, StateData]:
  """Current values of an attempt's dashboard States, by name."""
  declared = attempt.task.process.members.states
  return {
    name: state_data(cell.value, cell.updated_at)
    for name, cell in attempt.cells.items()
    if declared[name].ui
  }


def state_event(update: StateUpdate, *, start: int) -> StateEvent:
  """Websocket event of a State update, in its task's `start`."""
  value, truncated = state_value(update.value)
  return StateEvent(
    t='state',
    key=f'{update.process}/{update.id}',
    start=start,
    attempt=update.attempt,
    name=update.name,
    value=value,
    updated_at=update.updated_at,
    truncated=truncated,
  )


def log_data(entry: LogEntry, *, start: int | None, id: int = 0) -> LogData:
  """Wire shape of a log entry, emitted in `start`."""
  return LogData(
    id=id,
    ts=entry.ts,
    start=start,
    attempt=entry.attempt,
    level=entry.level,
    logger=entry.logger,
    msg=entry.msg,
  )


def control_data(action: ControlAction) -> ControlData:
  """Wire shape of a control action."""
  return ControlData(
    action=action.action,
    key=action.key,
    actor=action.actor,
    cause=action.cause,
    ts=action.ts,
  )


def restart_data(restart: RestartPolicy) -> RestartData:
  """Wire shape of a restart policy."""
  limit = restart.limit
  return RestartData(
    on=restart.on,
    delay=restart.delay,
    max_attempts=restart.max_attempts,
    backoff=restart.backoff,
    max_delay=restart.max_delay,
    reset_after=restart.reset_after,
    limit=None
    if limit is None
    else RestartLimitData(max_restarts=limit.max_restarts, within=limit.within),
  )


def process_data(
  process: type[Process[Any]],
  *,
  root: Path | None = None,
  groups: list[list[str]] | None = None,
) -> ProcessData:
  """Wire shape of a process class; its declaration's `file` is relative to `root` (default the working directory), its colocation from `groups`."""
  members = process.members
  declaration = process_node(process, root or Path.cwd(), groups=groups)
  return ProcessData(
    name=process.name,
    description=declaration['doc'],
    schema=process_schema(process),
    restart=restart_data(process.restart),
    class_name=process.__name__,
    module=process.__module__,
    requirements=[
      RequirementData(
        name=name,
        process=requirement.target.name,
        all=isinstance(requirement, RequirementAll),
      )
      for name, requirement in members.requirements.items()
    ],
    states=[
      StateMemberData(name=name, ui=state.ui, derived=isinstance(state, Derived))
      for name, state in members.states.items()
    ],
    streams=list(members.streams),
    rpcs=list(members.rpcs),
    metrics=list(members.metrics),
    declaration=declaration,
  )


def process_schema(process: type[Process[Any]]) -> dict[str, Any]:
  """JSON schema of a process's params model."""
  return params_model(process).model_json_schema()
