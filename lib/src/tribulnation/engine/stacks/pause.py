"""Pausing a stack: stop every task of it, dependents first.

Resuming is applying the stack again.
"""

from collections.abc import Sequence

from tribulnation.engine.process import TaskInfo

from .checks import Findings, Processes
from .model import StackSpec, task_key
from .planning import Draft, resolve_live, stop_steps


def pause_draft(
  spec: StackSpec,
  *,
  processes: Processes,
  live: Sequence[TaskInfo],
  busy: bool = False,
) -> Draft:
  """The stops that pause `spec`: every active task of it, dependents first.

  A pause neither starts nor restarts anything, and keeps nothing. Already
  stopped tasks get no step.

  Args:
    spec: The stack as stored.
    processes: Registered processes by name.
    live: Every task the runtime knows.
    busy: An apply or delete of the stack is in progress.
  """
  infos = {task_key(info.process, info.id): info for info in live}
  active = {
    key: info for key, info in infos.items() if info.status not in ('stopped', 'error')
  }
  findings = Findings()
  stopping = [t.key for t in spec.tasks if t.key in active]
  steps = stop_steps(stopping, active, resolve_live(active, processes), findings)
  if busy:
    message = (
      'an apply of this stack is in progress; confirming waits for it and plans again'
    )
    findings.warn('busy', message, keys=[])
  return Draft(steps=tuple(steps), findings=findings, desired=())
