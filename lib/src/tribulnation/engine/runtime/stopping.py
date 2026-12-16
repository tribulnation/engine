"""Stopping tasks: stop requests, dependency loss, ordered and cascading stops, auto-stop."""

from typing_extensions import TYPE_CHECKING, Awaitable, Callable
from contextvars import Context
from functools import partial
import asyncio
import logging

from tribulnation.engine.process import StopReason

from .handle import Edge
from .logging import log_in
from .task import Attempt, Key, Task, key_str

if TYPE_CHECKING:
  from .runtime import Runtime

logger = logging.getLogger(__name__)

RECANCEL_INTERVAL = 0.25
"""Seconds between cancellations of a run that hasn't ended yet."""


def request_stop(runtime: 'Runtime', task: Task, reason: StopReason, /):
  """Ask a task to stop: cancel its run, or end its wait, restart or recovery."""
  if not task.active:
    return
  if task.stop_requested is None:
    task.stop_requested = reason
  task.stop_signal.set()
  if task.unneeded is not None and task.unneeded is not asyncio.current_task():
    task.unneeded.cancel()
  task.unneeded = None
  attempt = task.attempt
  if attempt is not None and attempt.run is not None and not attempt.run.done():
    if attempt.reason is None:
      attempt.reason = reason
    cancel_run(attempt)
  runtime.events.notify()


def lose(edge: Edge, /):
  """A requirement stopped holding: stop the dependent's run with `'dependency'` (docs: concepts/requirements.md#when-a-requirement-is-lost)."""
  attempt = edge.dependent
  run = attempt.run
  if attempt.cleaning or run is None or run.done() or attempt.reason is not None:
    return
  attempt.reason = 'dependency'
  log_in(
    attempt,
    logger,
    logging.WARNING,
    'dependency lost: %s (%s)',
    edge.name,
    key_str(edge.key),
  )
  cancel_run(attempt)


def cancel_run(attempt: Attempt, /):
  """Cancel the attempt's run, then keep cancelling it until it ends.

  A run may swallow a cancellation, e.g. `asyncio.wait_for` on Python 3.11 when
  its inner await completes in the same loop iteration (engine#41). Past the
  process's `stop_timeout`, the run is abandoned: the supervisor moves on
  without it, and it is still cancelled until it ends.
  """
  run = attempt.run
  if run is None or run.done():
    return
  run.cancel()
  attempt.cancels += 1
  if attempt.canceller is None:
    attempt.canceller = asyncio.create_task(
      keep_cancelling(attempt), name=f'{attempt.label}:cancel', context=Context()
    )


async def keep_cancelling(attempt: Attempt, /):
  """Body of `cancel_run`'s follow-up: cancel again until the run ends, abandon it past the deadline."""
  run = attempt.run
  assert run is not None
  loop = asyncio.get_running_loop()
  timeout = attempt.task.process.stop_timeout
  deadline = loop.time() + timeout
  while not run.done():
    await asyncio.wait({run}, timeout=RECANCEL_INTERVAL)
    if run.done():
      break
    abandoned = attempt.abandoned
    if abandoned is not None and not abandoned.done() and loop.time() >= deadline:
      log_in(
        attempt,
        logger,
        logging.ERROR,
        'run ignored %d cancellations for %ss: abandoned, but it may still be '
        'running (and trading); cancelling it until it ends',
        attempt.cancels,
        timeout,
      )
      abandoned.set_result(None)
    run.cancel()
    attempt.cancels += 1
  if attempt.abandoned is not None and attempt.abandoned.done():
    if not run.cancelled():
      run.exception()  # retrieved, as the supervisor no longer awaits it
    log_in(
      attempt,
      logger,
      logging.WARNING,
      'abandoned run ended after %d cancellations',
      attempt.cancels,
    )
  elif attempt.cancels > 1:
    log_in(
      attempt,
      logger,
      logging.WARNING,
      'run ended after %d cancellations',
      attempt.cancels,
    )


async def stop_task(runtime: 'Runtime', task: Task, reason: StopReason, /):
  """Request a stop and wait for the supervisor, shielded from our caller."""
  request_stop(runtime, task, reason)
  if task.supervisor is not None:
    await asyncio.shield(task.supervisor)


async def stop_layers(
  runtime: 'Runtime | None',
  tasks: list[Task],
  reason: StopReason,
  /,
  *,
  announce: Callable[[Task], None] | None = None,
  stop: 'Callable[[Task, StopReason], Awaitable[None]] | None' = None,
):
  """Stop tasks layer by layer, each after every task among them that requires it.

  Args:
    runtime: The runtime the tasks belong to; `None` with `stop`.
    tasks: The tasks to stop; finished ones are skipped.
    reason: The stop reason.
    announce: Called with each task as its stop is requested.
    stop: Stops one task and waits until it finished; by default `stop_task`
      on `runtime`. The coordinator's asks the task's worker (docs: internals/workers.md#stops-and-loss).
  """
  if stop is None:
    assert runtime is not None
    stop = partial(stop_task, runtime)
  while remaining := [task for task in tasks if task.active]:
    required = {t.key for task in remaining for t in task.targets.values()}
    layer = [task for task in remaining if task.key not in required] or remaining
    for task in layer:
      if announce is not None:
        announce(task)
    await asyncio.gather(*(stop(task, reason) for task in layer))


async def cascade(runtime: 'Runtime', task: Task, actor: str, /):
  """Body of an explicit stop: stop `task`'s dependents first, then `task`.

  Every task involved is marked `cascading`, so none is auto-stopped meanwhile
  when its last dependent finishes.
  """
  dependents = runtime.graph.requirers(task.key)
  stopping = {task.key} | {t.key for t in dependents}
  for member in [task, *dependents]:
    member.cascading = True
    if member.unneeded is not None:
      member.unneeded.cancel()
      member.unneeded = None

  def announce(dependent: Task):
    """Attribute a cascaded stop to `actor`, naming the required task."""
    targets = [t.key for t in dependent.targets.values() if t.key in stopping]
    cause = targets[0] if targets else task.key
    runtime.events.record('stop', dependent, actor, cause=key_str(cause))

  await stop_layers(runtime, dependents, 'requested', announce=announce)
  await stop_task(runtime, task, 'requested')


def schedule_unneeded(runtime: 'Runtime', key: Key, /):
  """Stop an auto-started task after its grace period, if nothing requires it."""
  task = runtime.tasks.get(key)
  if (
    runtime.closing
    or task is None
    or task.explicit
    or task.cascading
    or not task.active
    or task.unneeded is not None
    or runtime.graph.needed(key)
  ):
    return
  own = task.process.unneeded_grace
  grace = max(runtime.auto_stop_grace if own is None else own, task.grace)
  task.unneeded = asyncio.create_task(
    stop_unneeded(runtime, task, grace),
    name=f'{key_str(key)}:unneeded',
    context=Context(),
  )


async def stop_unneeded(runtime: 'Runtime', task: Task, grace: float, /):
  """Body of the pending auto-stop."""
  await asyncio.sleep(grace)
  if runtime.closing or not task.active or runtime.graph.needed(task.key):
    task.unneeded = None
    return
  runtime.events.record('auto-stop', task, 'runtime')
  request_stop(runtime, task, 'requested')
