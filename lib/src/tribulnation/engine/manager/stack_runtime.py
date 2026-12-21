"""How stacks follow the runtime: control by process name, and the reconcile loop.

The apply drives tasks through `RuntimeControl`; the `Reconciler` listens to
control actions and status changes, detaching a stack when someone takes over
one of its tasks from outside it, and keeping every stack's drift and status
current.
"""

from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import asyncio
import logging

from typing_extensions import TYPE_CHECKING, Any

from tribulnation.engine.process import Status, TaskInfo
from tribulnation.engine.runtime import ControlAction
from tribulnation.engine.stacks.drift import drift, next_status, paused_drift
from tribulnation.engine.stacks.model import (
  AuditEntry,
  StackState,
  StackStatus,
  task_key,
)

if TYPE_CHECKING:
  from tribulnation.engine.runtime import Runtime
  from tribulnation.engine.workers import Coordinator

  from .stacks import Stacks

logger = logging.getLogger(__name__)

ENFORCED: frozenset[StackStatus] = frozenset({'applied', 'drifted'})
"""Statuses the engine keeps: re-applied on start, if configured."""
WATCHED: frozenset[StackStatus] = frozenset({'applied', 'drifted', 'paused'})
"""Statuses in which a takeover from outside the stack detaches it."""

SETTLE = 0.05
"""Seconds a reconcile waits after a status change, for related changes to land."""


def stack_actor(name: str, by: str, /) -> str:
  """The actor a stack's control actions are attributed to: `stack:<name> by <by>`,
  where `by` is the actor of the apply, pause or delete."""
  return f'stack:{name} by {by}'


def actor_stack(actor: str, /) -> str | None:
  """The stack a control action's actor names, if any.

  Both `stack:<name> by <actor>` and the older `stack:<name>` name `<name>`.
  """
  if not actor.startswith('stack:'):
    return None
  return actor.removeprefix('stack:').split(' by ', 1)[0]


def now() -> datetime:
  """The current UTC time."""
  return datetime.now(timezone.utc)


@dataclass(frozen=True)
class RuntimeControl:
  """The apply's `Control` over a runtime or coordinator, by process name."""

  runtime: 'Runtime | Coordinator'

  async def start(
    self, process: str, id: str, params: Mapping[str, Any], /, *, actor: str
  ) -> TaskInfo:
    """Start a task with raw params."""
    cls = self.runtime.process(process)
    return await self.runtime.start(cls, id, params, actor=actor)

  async def restart(
    self, process: str, id: str, params: Mapping[str, Any], /, *, actor: str
  ) -> TaskInfo:
    """Restart a task with raw params."""
    cls = self.runtime.process(process)
    return await self.runtime.restart(cls, id, params, actor=actor)

  async def stop(self, process: str, id: str, /, *, actor: str):
    """Stop a task and wait for its cleanup."""
    await self.runtime.stop(self.runtime.process(process), id, actor=actor)

  def status(self, process: str, id: str, /) -> tuple[Status, str | None] | None:
    """A task's status and error, if the task exists."""
    if (cls := self.runtime.processes.get(process)) is not None and (
      info := self.runtime.get(cls, id)
    ) is not None:
      return info.status, info.error

  async def changed(self, timeout: float, /):
    """Wait until a status may have changed, or `timeout` seconds."""
    event = self.runtime.events.changed
    with suppress(TimeoutError):
      await asyncio.wait_for(event.wait(), timeout)


@dataclass(eq=False)
class Reconciler:
  """Keeps every stack's drift and status current, and detaches stacks taken over from outside.

  A takeover is a stop of a stack's task by anyone but the stack, a start or
  restart that leaves it with other params than the stack's, or, while the
  stack is paused, any start, restart or auto-start of one of its tasks (a
  stop then agrees with the pause). The engine then stops holding the stack
  to its spec (it doesn't fight the person) until it is resumed or applied
  again.
  """

  stacks: 'Stacks'
  wake: asyncio.Event = field(default_factory=asyncio.Event)
  """Set to reconcile soon."""
  dirty: set[str] = field(default_factory=set)
  """Stacks whose status changed outside an apply, to store."""
  pending: list[AuditEntry] = field(default_factory=list)
  """Audit entries of detaches, to record."""
  touched: dict[str, ControlAction] = field(default_factory=dict)
  """Outside starts and restarts (and, while paused, auto-starts) of stacks'
  tasks by `process/id`, judged once settled."""
  loop: asyncio.Task[None] | None = None

  def start(self):
    """Follow control actions and status changes, and reconcile at once."""
    events = self.stacks.runtime.events
    events.control_handlers.append(self.controlled)
    events.change_handlers.append(self.changed)
    self.wake.set()
    self.loop = asyncio.create_task(self.run(), name='stacks:reconcile')

  async def stop(self):
    """Stop following the runtime and reconciling; store what's pending."""
    events = self.stacks.runtime.events
    with suppress(ValueError):
      events.control_handlers.remove(self.controlled)
    with suppress(ValueError):
      events.change_handlers.remove(self.changed)
    if self.loop is not None:
      self.loop.cancel()
      with suppress(asyncio.CancelledError):
        await self.loop
      self.loop = None
    await self.flush()

  def controlled(self, action: ControlAction, /):
    """A control action on a stack's task from outside it: a stop detaches the
    stack; a start or restart is judged at the next reconcile, once it settled.

    While the stack is paused, a stop agrees with the pause and is no takeover,
    and an auto-start (another task requiring one of its tasks) counts as a start.
    A task stopping itself is no takeover either: the reconcile sees it `stopped`.
    """
    name = self.stacks.members().get(action.key)
    if (
      name is None
      or action.actor in ('runtime', action.key)
      or actor_stack(action.actor) == name
      or (status := self.stacks.states[name].status) not in WATCHED
    ):
      return
    paused = status == 'paused'
    if action.action == 'stop' and not paused:
      reason = f'{action.key} stopped by {action.actor}'
      if action.cause is not None:
        reason += f' (requires {action.cause})'
      self.detach(name, reason, action)
    elif action.action in ('start', 'restart') or (
      paused and action.action == 'auto-start'
    ):
      self.touched[action.key] = action
      self.wake.set()

  def detach(self, name: str, reason: str, action: ControlAction):
    """Mark a stack `detached` by the outside `action`, to log, store and audit."""
    state = self.stacks.states[name]
    logger.warning(
      'stack %s detached: %s %s by %s (cause: %s): %s',
      name,
      action.action,
      action.key,
      action.actor,
      action.cause or 'none',
      reason,
    )
    self.stacks.set(replace(state, status='detached', reason=reason))
    self.dirty.add(name)
    self.pending.append(
      AuditEntry(
        stack=name, ts=action.ts, actor=action.actor, action='detach', note=reason
      )
    )
    self.wake.set()

  def takeover(
    self,
    state: StackState,
    *,
    settled: Mapping[str, ControlAction],
    live: Mapping[str, TaskInfo],
  ) -> tuple[str, ControlAction] | None:
    """Why settled outside starts or restarts detach `state`, and the first such action.

    While paused, any start, restart or auto-start of its tasks is a takeover:
    a paused stack expects none to run. Else a start or restart is one if it
    left the task with other params than the stack's; one with the same params
    (a bounce, a fix) is not.
    """
    processes = self.stacks.runtime.processes
    params = {d.key for d in drift(state.spec, live, processes) if d.kind == 'params'}
    paused = state.status == 'paused'
    for task in state.spec.tasks:
      if (action := settled.get(task.key)) is not None:
        if paused:
          verb = (
            'auto-started' if action.action == 'auto-start' else f'{action.action}ed'
          )
          return f'{task.key} {verb} by {action.actor} while paused', action
        elif task.key in params:
          return (
            f'{task.key} {action.action}ed with other params by {action.actor}',
            action,
          )

  def changed(self, info: TaskInfo, /):
    """A task's status changed: reconcile soon."""
    self.wake.set()

  async def run(self):
    """Reconcile on every wake-up, and at least every `reconcile_interval` seconds.

    A wake-up waits `SETTLE` seconds first, so a restart's brief `stopped`
    between its stop and its start isn't reported as drift.
    """
    while True:
      with suppress(TimeoutError):
        await asyncio.wait_for(self.wake.wait(), self.stacks.config.reconcile_interval)
        await asyncio.sleep(SETTLE)
      self.wake.clear()
      try:
        await self.reconcile()
      except Exception:
        logger.exception('stack reconcile failed')

  async def reconcile(self):
    """Compare every stack with what runs: update drift and status, store changes.

    Failed tasks are left to their restart policies; this only reports. A
    held status (applying, paused, detached, failed, deleting) doesn't change
    here, but for takeovers. A paused stack expects none of its tasks to run:
    its drift is the ones that do.
    """
    processes = self.stacks.runtime.processes
    live = {
      task_key(info.process, info.id): info for info in self.stacks.runtime.list()
    }
    restarting = {task_key(*key) for key in self.stacks.runtime.graph.reserved}
    settled = {
      key: action
      for key, action in self.touched.items()
      if key not in restarting
      and (key not in live or live[key].status not in ('starting', 'waiting'))
    }
    for key in settled:
      del self.touched[key]
    for name, state in list(self.stacks.states.items()):
      touched = any(task.key in settled for task in state.spec.tasks)
      if (
        touched
        and state.status in WATCHED
        and (taken := self.takeover(state, settled=settled, live=live))
      ):
        reason, action = taken
        self.detach(name, reason, action)
        state = self.stacks.states[name]
      if state.status == 'paused':
        found = paused_drift(state.spec, live, restarting=restarting)
      else:
        found = drift(state.spec, live, processes, restarting=restarting)
      status = next_status(state.status, found)
      if status != state.status or found != state.drift:
        self.stacks.set(replace(state, status=status, drift=found))
        if status != state.status:
          self.dirty.add(name)
    await self.flush()

  async def flush(self):
    """Store the statuses and audit entries changed outside applies."""
    while self.dirty:
      name = self.dirty.pop()
      if (state := self.stacks.states.get(name)) is not None:
        await self.stacks.db.save(state, now=now())
    while self.pending:
      await self.stacks.db.record(self.pending.pop(0))
