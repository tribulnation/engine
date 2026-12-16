"""Applying a plan: its steps in order, waiting for each start layer to run.

Stops come first, dependents before what they require. Then each start layer
is created and restarted, and must be `running` before the next layer begins.
The first failure ends the apply: what was done stays done, the rest is
skipped, and the result says which step failed and why.
"""

from collections.abc import Mapping, Sequence
import asyncio

from typing_extensions import Any, Protocol

from tribulnation.engine.process import Status

from .model import ApplyResult, Plan, PlanStep, StepResult


class Control(Protocol):
  """The control plane a plan is applied through, by process name."""

  async def start(
    self, process: str, id: str, params: Mapping[str, Any], /, *, actor: str
  ) -> object:
    """Start a task with raw params."""
    ...

  async def restart(
    self, process: str, id: str, params: Mapping[str, Any], /, *, actor: str
  ) -> object:
    """Restart a task with raw params."""
    ...

  async def stop(self, process: str, id: str, /, *, actor: str):
    """Stop a task and wait for its cleanup."""
    ...

  def status(self, process: str, id: str, /) -> tuple[Status, str | None] | None:
    """A task's status and error, if the task exists."""
    ...

  async def changed(self, timeout: float, /):
    """Wait until some task's status may have changed, or `timeout` seconds."""
    ...


class StepFailed(Exception):
  """A step failed; its message says why."""

  def __init__(self, step: PlanStep, message: str):
    self.step = step
    super().__init__(message)


async def execute(
  plan: Plan, control: Control, *, actor: str, ready_timeout: float
) -> ApplyResult:
  """Apply `plan`'s steps in order through `control`, attributed to `actor`.

  Args:
    plan: The plan; `unchanged` steps do nothing.
    control: The control plane.
    actor: Who the control actions are attributed to, e.g. `stack:btc by ops`.
    ready_timeout: Seconds each start layer may take to reach `running`.
  """
  done: list[StepResult] = []
  issued: list[PlanStep] = []
  """The current start layer's steps issued so far: done, unless one fails."""
  actions = plan.actions
  try:
    for step in [s for s in actions if s.action == 'stop']:
      await attempt(step, control.stop(step.process, step.id, actor=actor))
      done.append(StepResult(key=step.key, action=step.action, outcome='done'))
    starts = [s for s in actions if s.action in ('create', 'restart')]
    for layer in sorted({s.layer for s in starts}):
      issued = []
      for step in [s for s in starts if s.layer == layer]:
        params = step.params or {}
        call = control.start if step.action == 'create' else control.restart
        await attempt(step, call(step.process, step.id, params, actor=actor))
        issued.append(step)
      await wait_running(issued, control, timeout=ready_timeout)
      done += [StepResult(key=s.key, action=s.action, outcome='done') for s in issued]
  except StepFailed as exc:
    failed = StepResult(
      key=exc.step.key, action=exc.step.action, outcome='failed', error=str(exc)
    )
    done += [
      StepResult(key=s.key, action=s.action, outcome='done')
      for s in issued
      if s.key != failed.key
    ]
    finished = {r.key for r in done} | {failed.key}
    skipped = [
      StepResult(key=s.key, action=s.action, outcome='skipped')
      for s in actions
      if s.key not in finished
    ]
    reason = f'{exc.step.action} {exc.step.key}: {exc}'
    return ApplyResult(ok=False, steps=(*done, failed, *skipped), reason=reason)
  return ApplyResult(ok=True, steps=tuple(done))


async def attempt(step: PlanStep, call: Any):
  """Await one control call, turning any refusal or error into `StepFailed`."""
  try:
    await call
  except asyncio.CancelledError:
    raise
  except Exception as exc:
    raise StepFailed(step, f'{type(exc).__name__}: {exc}') from exc


async def wait_running(steps: Sequence[PlanStep], control: Control, *, timeout: float):
  """Wait until every step's task is `running`.

  Raises:
    StepFailed: for the first task that finished meanwhile, or the first not
      running after `timeout` seconds.
  """
  loop = asyncio.get_running_loop()
  deadline = loop.time() + timeout
  while True:
    pending: list[tuple[PlanStep, Status | None]] = []
    for step in steps:
      state = control.status(step.process, step.id)
      status, error = (None, None) if state is None else state
      if status in ('stopped', 'error', None):
        detail = f': {error}' if error else ''
        raise StepFailed(step, f'ended as {status or "missing"} before running{detail}')
      if status != 'running':
        pending.append((step, status))
    if not pending:
      return
    remaining = deadline - loop.time()
    if remaining <= 0:
      step, status = pending[0]
      raise StepFailed(step, f'not running after {timeout:g}s (still {status})')
    await control.changed(min(remaining, 0.5))
