"""The manager's stacks: plan, apply, pause, resume and delete, persisted.

Every write to a stack goes through one planner: the plan is computed against
the live tasks, and applying needs the plan's token, so what is applied is what
was shown. Tasks outside any stack
stay unmanaged and behave as before.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
import asyncio
import logging

from typing_extensions import TYPE_CHECKING, Literal

from tribulnation.engine.config import DaemonConfig
from tribulnation.engine.runtime.events import call
from tribulnation.engine.stacks.apply import execute
from tribulnation.engine.stacks.model import (
  NAME,
  ApplyResult,
  AuditEntry,
  LiveTask,
  Plan,
  ReapplyStatus,
  StackSpec,
  StackState,
  task_key,
)
from tribulnation.engine.stacks.checks import Findings, as_json
from tribulnation.engine.stacks.kinds import Kinds, expand
from tribulnation.engine.stacks.pause import pause_draft
from tribulnation.engine.stacks.planning import (
  PlanRejected,
  confirmed,
  draft,
  finish,
  same_token,
  token_of,
)

from .stack_wire import BatchResponse
from .stack_runtime import ENFORCED, Reconciler, RuntimeControl, now, stack_actor
from .stack_store import StackStore
from .store import Store

if TYPE_CHECKING:
  from tribulnation.engine.runtime import Runtime
  from tribulnation.engine.workers import Coordinator

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class Stacks:
  """Named groups of desired tasks: planned, applied and kept matching.

  A task belongs to at most one stack. A stack's control actions are
  attributed to `stack:<name> by <actor>`; a stop of one of its tasks by an
  actor outside it detaches it (`Reconciler`). A class stack is expanded by its kind
  (`stacks.kinds`) on every apply, resume and re-apply.
  """

  runtime: 'Runtime | Coordinator'
  store: Store
  config: DaemonConfig.StacksConfig = field(default_factory=DaemonConfig.StacksConfig)
  states: dict[str, StackState] = field(default_factory=dict)
  """Every stack by name, with its drift as of the last reconcile."""
  handlers: list[Callable[[StackState], None]] = field(default_factory=list)
  """Called with a stack whenever its spec, status or drift changes."""
  removed_handlers: list[Callable[[str], None]] = field(default_factory=list)
  """Called with the name of every deleted stack."""
  lock: asyncio.Lock = field(default_factory=asyncio.Lock)
  """Held by every apply, so plans are confirmed and applied one at a time."""
  kinds: Kinds = field(default_factory=dict)
  """Registered stack kinds by name."""
  reapply_status: ReapplyStatus = 'off'
  """Where the re-apply on start is (`GET /api/health`'s `reapply`)."""
  reapplying: asyncio.Task[None] | None = None
  """The background re-apply on start, from `start_reapply`."""
  reapply_skip: set[str] = field(default_factory=set)
  """Stacks the re-apply on start leaves alone: changed by a person while it runs
  (applied, paused, resumed or deleted, or one of its tasks stopped, started or restarted)."""

  def __post_init__(self):
    self.db = StackStore(self.store)
    self.reconciler = Reconciler(self)

  # Lifecycle

  async def open(self):
    """Load the stored stacks, follow control actions, and start reconciling."""
    for state in await self.db.load():
      self.states[state.spec.name] = state
    self.reconciler.start()

  def start_reapply(self):
    """Run `reapply` in the background if `reapply_on_start`, so the API serves meanwhile.

    Only `pause --all` ends it (`stop_reapply`); `close` cancels it.
    """
    if not self.config.reapply_on_start:
      return
    self.reapply_status = 'running'

    async def run():
      try:
        ok = await self.reapply()
      except Exception:
        logger.exception('re-apply on start raised')
        self.reapply_status = 'failed'
      else:
        if self.reapply_status == 'running':
          self.reapply_status = 'done' if ok else 'failed'
          logger.info('re-apply on start %s', self.reapply_status)

    self.reapplying = asyncio.create_task(run(), name='stacks:reapply')

  async def stop_reapply(self, actor: str):
    """End the re-apply on start if it runs, and wait until it has: `pause --all`
    wins over it, and doesn't wait for the stack it is applying.

    That stack is kept as it was before (with what it had started), like the
    stacks after it, so the pause that follows covers them all alike.
    """
    task = self.reapplying
    if task is None or task.done():
      return
    if self.reapply_status == 'running':
      logger.warning('re-apply on start stopped by %s', actor)
      self.reapply_status = 'stopped'
    task.cancel()
    await asyncio.wait({task})

  async def settle(self, key: str):
    """Wait for the apply of task `key`'s stack if the re-apply on start is applying it."""
    if (
      self.reapply_status == 'running'
      and (name := self.members().get(key)) is not None
      and (state := self.states.get(name)) is not None
      and state.status == 'applying'
    ):
      async with self.lock:
        pass

  def skip(self, key: str):
    """Make the running re-apply on start leave task `key`'s stack alone."""
    if (name := self.members().get(key)) is not None:
      self.leave(name, f'task {key} changed')

  def leave(self, name: str, why: str):
    """Make the running re-apply on start leave stack `name` alone."""
    if self.reapply_status == 'running' and name not in self.reapply_skip:
      logger.info('re-apply on start leaves stack %s: %s', name, why)
      self.reapply_skip.add(name)

  async def reapply(self) -> bool:
    """Re-apply every `applied` or `drifted` stack once, as actor `engine`.

    A stack whose plan has errors, or whose apply raises, is `failed`. A stack a person
    changed since it started (`reapply_skip`) is left as it is. False if a stack raised.
    """
    ok = True
    for name, state in list(self.states.items()):
      if state.status not in ENFORCED:
        continue
      async with self.lock:
        stored = self.states.get(name)
        if (
          stored is None
          or stored.status not in ENFORCED
          or stored.spec != state.spec
          or name in self.reapply_skip
        ):
          continue  # changed by a person meanwhile
        try:
          await self.apply_locked(
            stored.spec, actor='engine', confirm=None, action='reapply'
          )
        except asyncio.CancelledError:
          # Shut down or `pause --all`: keep it as it was, as are the ones after it.
          await asyncio.shield(self.save(stored))
          raise
        except PlanRejected as exc:
          errors = '; '.join(e.message for e in exc.plan.errors) or str(exc)
          reason = f'not re-applied on start: {errors}'
          logger.info('stack %s %s', name, reason)
          await self.save(replace(stored, status='failed', reason=reason))
          await self.record(
            AuditEntry(
              stack=name,
              ts=now(),
              actor='engine',
              action='reapply',
              plan=exc.plan,
              note=reason,
            )
          )
        except Exception as exc:
          logger.exception('stack %s: re-apply on start raised', name)
          ok = False
          current = self.states.get(name, stored)
          reason = f're-apply on start raised: {exc!r}'
          try:
            await self.save(replace(current, status='failed', reason=reason))
          except Exception:
            logger.exception('stack %s: storing it failed raised', name)
    return ok

  async def close(self):
    """Cancel the re-apply on start, stop reconciling and following the
    runtime; store what's pending."""
    if (task := self.reapplying) is not None:
      task.cancel()
      await asyncio.wait({task})
    await self.reconciler.stop()

  # Reading

  def members(self) -> dict[str, str]:
    """The stack of every managed task, by `process/id`."""
    return {
      task.key: name for name, state in self.states.items() for task in state.spec.tasks
    }

  def get(self, name: str, /) -> StackState:
    """A stack with its live tasks.

    Raises:
      KeyError: if there is no such stack.
    """
    if name not in self.states:
      raise KeyError(f'No stack named {name!r}.')
    return self.view(self.states[name])

  def all(self) -> list[StackState]:
    """Every stack with its live tasks, by name."""
    return [self.view(self.states[name]) for name in sorted(self.states)]

  def view(self, state: StackState, /) -> StackState:
    """`state` with its tasks as they are now."""
    infos = {task_key(i.process, i.id): i for i in self.runtime.list()}
    live = tuple(
      LiveTask(
        process=info.process,
        id=info.id,
        params=as_json(info.params),
        status=info.status,
        stack=state.spec.name,
      )
      for task in state.spec.tasks
      if (info := infos.get(task.key)) is not None
    )
    return replace(state, live=live)

  async def audit(
    self, name: str | None = None, /, *, limit: int = 50
  ) -> list[AuditEntry]:
    """The newest audit entries of the stack `name`, or of every stack, newest first,
    queued ones stored first; also deleted stacks'."""
    await self.reconciler.flush()
    return await self.db.audit(name, limit=limit)

  # Planning

  async def plan(
    self,
    spec: StackSpec,
    *,
    delete: bool = False,
    release: bool = False,
    pause: bool = False,
  ) -> tuple[Plan, StackSpec]:
    """The plan that makes live tasks match `spec`, with every finding, and the
    spec with normalized params as it will be stored; changes nothing.

    A class stack is expanded first (`expanded`), except for a delete or a
    pause, which use its stored tasks.

    Args:
      spec: The desired stack; for a delete or a pause, the stored one.
      delete: Plan the stack's removal, stopping its tasks.
      release: With `delete`, remove the stack but leave its tasks running, unmanaged.
      pause: Plan pausing the stack: stop every task of it.

    Raises:
      ValueError: if the name isn't a valid stack name.
    """
    if not NAME.match(spec.name):
      raise ValueError(
        f'invalid stack name {spec.name!r}: use letters, digits, ".", "_" and "-"'
      )
    stored = self.states.get(spec.name)
    processes = self.runtime.processes
    if pause:
      busy = stored is not None and stored.status in ('applying', 'deleting')
      stack = pause_draft(
        spec, processes=processes, live=self.runtime.list(), busy=busy
      )
    elif release:
      target = StackSpec(name=spec.name)
      stack = draft(
        target, previous=None, processes=processes, live=[], members=self.members()
      )
    else:
      found = Findings()
      if not delete:
        spec = self.expanded(spec, stored, found)
      stack = draft(
        spec,
        previous=None if stored is None else stored.spec,
        processes=processes,
        live=self.runtime.list(),
        members=self.members(),
        delete=delete,
        findings=found,
      )
    plan = finish(stack, spec, delete=delete, pause=pause)
    return plan, spec if pause else replace(spec, tasks=stack.desired)

  def expanded(
    self,
    spec: StackSpec,
    stored: StackState | None,
    findings: Findings,
  ) -> StackSpec:
    """`spec` with a class stack's tasks expanded from its params (`stacks.kinds.expand`).

    If that fails, the tasks are the stored ones (none for a new stack), so the
    plan is blocked by its errors and stops nothing because of them. A plain
    `spec` for a `stored` class stack is an error: delete it first.
    """
    if spec.kind is None:
      if stored is not None and (kind := stored.spec.kind) is not None:
        message = (
          f'{spec.name} is a {kind} stack; send kind and params, or delete it '
          'and create it again as a plain stack'
        )
        findings.error('stack-kind-change', message, kind=kind)
      return spec
    tasks = expand(spec, findings, kinds=self.kinds)
    if tasks is None:
      tasks = () if stored is None else stored.spec.tasks
    return replace(spec, tasks=tasks)

  # Writing

  async def apply(
    self,
    spec: StackSpec,
    *,
    actor: str,
    confirm: str,
    action: Literal['apply', 'resume', 'reapply', 'pause'] = 'apply',
  ) -> tuple[Plan, ApplyResult]:
    """Re-plan `spec`, and apply it if its token is still `confirm` and nothing blocks it.

    The stack is stored with the new spec before the first step, so an apply
    that fails part way leaves it `failed` with what it wants, and applying
    again continues from what runs. With action `pause`, `spec` is the stored
    one and the plan is its pause.

    Raises:
      PlanRejected: if the plan changed since `confirm`, or is blocked.
      ValueError: if the name isn't a valid stack name.
    """
    async with self.lock:
      return await self.apply_locked(spec, actor=actor, confirm=confirm, action=action)

  async def apply_locked(
    self,
    spec: StackSpec,
    *,
    actor: str,
    confirm: str | None,
    action: Literal['apply', 'resume', 'reapply', 'pause'] = 'apply',
    note: str | None = None,
  ) -> tuple[Plan, ApplyResult]:
    """`apply`, with `lock` held by the caller; `confirm` `None` applies the plan
    made here unless it is blocked (the engine's re-apply, and each stack of a
    `pause --all` or `resume --all`, which nobody confirms one by one). `note`
    goes into the audit entry."""
    pause = action == 'pause'
    plan, normalized = await self.plan(spec, pause=pause)
    confirmed(plan, confirm)
    if action != 'reapply':
      self.leave(spec.name, f'{action} by {actor}')
    stored = self.states.get(spec.name)
    state = StackState(
      spec=normalized,
      status='applying',
      applied_at=None if stored is None else stored.applied_at,
      applied_by=None if stored is None else stored.applied_by,
    )
    result = await self.run(plan, state, actor=actor)
    if not result.ok:
      state = replace(state, status='failed', reason=result.reason)
    elif pause:
      state = replace(state, status='paused', reason=f'paused by {actor}')
    else:
      state = replace(state, status='applied', applied_at=now(), applied_by=actor)
    await self.save(state)
    await self.record(
      AuditEntry(
        stack=spec.name,
        ts=now(),
        actor=actor,
        action=action,
        plan=plan,
        result=result,
        note=note,
      )
    )
    self.reconciler.wake.set()
    return plan, result

  async def delete(
    self,
    name: str,
    *,
    actor: str,
    confirm: str,
    release: bool = False,
  ) -> tuple[Plan, ApplyResult]:
    """Re-plan the stack's removal and apply it if `confirm` still matches.

    Its tasks are stopped, dependents first, unless `release` leaves them
    running, unmanaged. If a stop fails, the stack stays, `failed`.

    Raises:
      KeyError: if there is no such stack.
      PlanRejected: if the plan changed since `confirm`, or is blocked.
    """
    async with self.lock:
      spec = self.get(name).spec
      plan, _ = await self.plan(spec, delete=True, release=release)
      confirmed(plan, confirm)
      self.leave(name, f'deleted by {actor}')
      state = replace(self.states[name], status='deleting', reason=None)
      result = await self.run(plan, state, actor=actor)
      entry = AuditEntry(
        stack=name, ts=now(), actor=actor, action='delete', plan=plan, result=result
      )
      if result.ok:
        del self.states[name]
        await self.db.delete(name)
        for handler in self.removed_handlers:
          call(handler, name)
      else:
        await self.save(replace(state, status='failed', reason=result.reason))
      await self.record(entry)
      return plan, result

  async def pause(
    self,
    name: str,
    *,
    actor: str,
    confirm: str,
  ) -> tuple[Plan, ApplyResult]:
    """Re-plan pausing a stack and apply it if `confirm` still matches.

    Every task of it is stopped, dependents first (`stacks.pause`). The stack
    is then `paused`, or `failed` if a stop failed. Resuming (applying it
    again) restarts them.

    Raises:
      KeyError: if there is no such stack.
      PlanRejected: if the plan changed since `confirm`, or is blocked.
    """
    spec = self.get(name).spec
    return await self.apply(spec, actor=actor, confirm=confirm, action='pause')

  # Every stack at once

  async def batch(self, action: Literal['pause', 'resume']) -> BatchResponse:
    """One plan per stack that `pause --all` or `resume --all` covers, in the
    order they would be applied, and the batch's token; changes nothing.

    A pause covers every stack that isn't `paused`, a stack whose pause would
    stop another's tasks after that stack (`pause_order`). A resume covers the
    `paused` stacks a `pause --all` paused while the engine kept them running
    (`applied` or `drifted`), the last paused first; one resumed, paused or
    applied since by hand is left alone, and so is one that was `failed` or
    `detached`. A stack deleted meanwhile is skipped.

    The token covers the action and which stacks, not their steps or order:
    tasks that change state between plan and confirm don't refuse the batch;
    the order is worked out again, and each stack planned again on its turn.
    """
    plans: list[Plan] = []
    if action == 'pause':
      by_name: dict[str, Plan] = {}
      for name in sorted(n for n, s in self.states.items() if s.status != 'paused'):
        if (state := self.states.get(name)) is not None:
          by_name[name] = (await self.plan(state.spec, pause=True))[0]
      plans = [by_name[n] for n in pause_order(by_name, self.members())]
    else:
      paused: list[tuple[datetime, int, str]] = []
      for name in sorted(n for n, s in self.states.items() if s.status == 'paused'):
        last = await self.audit(name, limit=1)
        if (
          last
          and last[0].action == 'pause'
          and (seq := batch_seq(last[0].note)) is not None
        ):
          paused.append((last[0].ts, seq, name))
      for _, _, name in sorted(paused, reverse=True):
        if (state := self.states.get(name)) is not None:
          plans.append((await self.plan(state.spec))[0])
    token = token_of([action, sorted(p.stack for p in plans)])
    return BatchResponse(action=action, token=token, plans=plans)

  async def apply_all(
    self, action: Literal['pause', 'resume'], *, actor: str, confirm: str
  ) -> BatchResponse:
    """Re-plan `batch(action)` and, if its token is still `confirm`, pause or
    resume each stack in turn, as a single pause or resume does.

    A stack whose plan is blocked when its turn comes, or that fails, is
    reported and the rest go ahead: an emergency stop stops what it can.

    A confirmed `pause --all` ends the re-apply on start first (`stop_reapply`).

    Raises:
      BatchChanged: if the batch's token is no longer `confirm`.
    """
    if action == 'pause' and self.reapply_status == 'running':
      if not same_token((batch := await self.batch(action))['token'], confirm):
        raise BatchChanged(batch)
      await self.stop_reapply(actor)
    async with self.lock:
      batch = await self.batch(action)
      if not same_token(batch['token'], confirm):
        raise BatchChanged(batch)
      results: dict[str, ApplyResult] = {}
      for seq, plan in enumerate(batch['plans']):
        try:
          state = self.get(plan.stack)
          enforced = state.status in ENFORCED
          note = f'{PAUSE_ALL} {seq}' if action == 'pause' and enforced else None
          _, results[plan.stack] = await self.apply_locked(
            state.spec, actor=actor, confirm=None, action=action, note=note
          )
        except Exception as exc:
          results[plan.stack] = ApplyResult(ok=False, reason=str(exc))
      batch['results'] = results
      return batch

  async def run(self, plan: Plan, state: StackState, *, actor: str) -> ApplyResult:
    """Store `state` (`applying` or `deleting`), then execute the plan's steps."""
    await self.save(state)
    logger.info('%s stack %s by %s', state.status, plan.stack, actor)
    try:
      return await execute(
        plan,
        RuntimeControl(self.runtime),
        actor=stack_actor(plan.stack, actor),
        ready_timeout=self.config.ready_timeout,
      )
    except BaseException:
      await asyncio.shield(
        self.save(replace(state, status='failed', reason='apply interrupted'))
      )
      raise

  # Helpers

  def set(self, state: StackState, /):
    """Replace a stack in memory and tell the handlers."""
    self.states[state.spec.name] = state
    if self.handlers:
      view = self.view(state)
      for handler in self.handlers:
        call(handler, view)

  async def save(self, state: StackState, /):
    """Replace a stack in memory, tell the handlers, and store it."""
    stamp = now()
    state = replace(state, updated_at=stamp)
    self.set(state)
    self.reconciler.dirty.discard(state.spec.name)
    await self.db.save(state, now=stamp)

  async def record(self, entry: AuditEntry, /):
    """Append an audit entry, after the pending ones, so the log keeps their order."""
    await self.reconciler.flush()
    await self.db.record(entry)


PAUSE_ALL = 'pause --all'
"""Audit note of a pause made by `pause --all` of a running stack, with its place
in the batch (`pause --all 3`); `resume --all` resumes those."""


def batch_seq(note: str | None, /) -> int | None:
  """A `pause --all` note's place in its batch; None for any other note."""
  if note is None or not note.startswith(f'{PAUSE_ALL} '):
    return None
  seq = note.removeprefix(f'{PAUSE_ALL} ')
  return int(seq) if seq.isdigit() else None


class BatchChanged(Exception):
  """A confirmed `pause --all` or `resume --all` changed since it was planned."""

  def __init__(self, batch: BatchResponse):
    self.batch = batch
    """The batch as it is now."""
    super().__init__(
      f'{batch["action"]} --all changed since it was planned: plan again'
    )


def pause_order(plans: Mapping[str, Plan], members: Mapping[str, str], /) -> list[str]:
  """Stacks in pause order: one whose pause would stop tasks of another stack
  goes after it, so pausing never stops another stack's tasks (which would
  detach it). Otherwise by name; a cycle is broken in name order."""
  before = {
    name: {
      members[key]
      for step in plan.steps
      for key in step.disrupts
      if members.get(key) not in (None, name) and members[key] in plans
    }
    for name, plan in plans.items()
  }
  order: list[str] = []

  def visit(name: str, path: frozenset[str]):
    if name in order or name in path:
      return
    for other in sorted(before[name]):
      visit(other, path | {name})
    order.append(name)

  for name in sorted(plans):
    visit(name, frozenset())
  return order
