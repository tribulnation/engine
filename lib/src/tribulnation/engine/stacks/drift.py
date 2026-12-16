"""Drift: how a stack's tasks differ from what runs.

A task waiting for a restart (`starting`), for its requirements (`waiting`) or
stopping is not drift: its restart policy handles it. Drift is what no policy
will fix: a missing task, one that finished, or one with other params. A
paused stack expects none of its tasks to run: one that runs is drift.
"""

from collections.abc import Mapping

from typing_extensions import AbstractSet, Any

from tribulnation.engine.process import Process, TaskInfo, params_model

from .model import Drift, ParamChange, StackSpec, StackStatus
from .checks import as_json
from .planning import diff

HELD: frozenset[StackStatus] = frozenset({
  'applying',
  'paused',
  'detached',
  'failed',
  'deleting',
})
"""Statuses drift doesn't change: set by applies, pauses, deletes and takeovers only."""


def drift(
  spec: StackSpec,
  live: Mapping[str, TaskInfo],
  processes: Mapping[str, type[Process[Any]]],
  *,
  restarting: AbstractSet[str] = frozenset(),
) -> tuple[Drift, ...]:
  """Every desired task of `spec` that doesn't match its live task.

  Args:
    spec: The stack.
    live: Every task the runtime knows, by `process/id`.
    processes: Registered processes by name, to normalize desired params.
    restarting: Tasks being restarted: between their stop and their start,
      they are not drift.
  """
  found: list[Drift] = []
  for task in spec.tasks:
    key = task.key
    info = live.get(key)
    if key in restarting:
      continue
    elif info is None:
      found.append(Drift(key=key, kind='missing', message=f'{key} is not running'))
    elif info.status == 'error':
      message = f'{key} failed with no restart left: {info.error}'
      found.append(Drift(key=key, kind='failed', message=message))
    elif info.status == 'stopped':
      message = f'{key} stopped ({info.stop_reason or "no reason"})'
      found.append(Drift(key=key, kind='stopped', message=message))
    elif (changes := params_drift(task.params, info, processes)) is not None:
      message = f'{key} runs with other params: {", ".join(changes)}'
      found.append(Drift(key=key, kind='params', message=message, diff=changes))
  return tuple(found)


def paused_drift(
  spec: StackSpec,
  live: Mapping[str, TaskInfo],
  *,
  restarting: AbstractSet[str] = frozenset(),
) -> tuple[Drift, ...]:
  """Every task of paused `spec` that is active: a paused stack expects none.

  A task that is stopping is on its way and not drift; one being restarted
  is judged once its restart settled.
  """
  found: list[Drift] = []
  for task in spec.tasks:
    info = live.get(task.key)
    if (
      task.key not in restarting
      and info is not None
      and info.status not in ('stopping', 'stopped', 'error')
    ):
      message = f'{task.key} runs while the stack is paused'
      found.append(Drift(key=task.key, kind='running', message=message))
  return tuple(found)


def params_drift(
  desired: Mapping[str, Any],
  info: TaskInfo,
  processes: Mapping[str, type[Process[Any]]],
) -> dict[str, ParamChange] | None:
  """The changed fields from live params to desired ones, if they differ."""
  live = as_json(info.params)
  if (cls := processes.get(info.process)) is not None:
    try:
      wanted = as_json(params_model(cls).model_validate(dict(desired)))
    except ValueError:
      wanted = dict(desired)
  else:
    wanted = dict(desired)
  if changes := diff(live, wanted):
    return changes


def next_status(status: StackStatus, found: tuple[Drift, ...]) -> StackStatus:
  """The status after a reconcile: held statuses stay, the rest follow drift."""
  if status in HELD:
    return status
  else:
    return 'drifted' if found else 'applied'
