"""The attempt loop of one task: readiness, run, cleanup, restart (docs: internals/task-lifecycle.md#running-and-ending)."""

from typing_extensions import TYPE_CHECKING
import asyncio
import logging
import traceback

from tribulnation.engine.process import ControlError, Status, StopReason
from tribulnation.engine.process.loops import may_shut_down

from .stopping import cancel_run
from .task import Attempt, Task

if TYPE_CHECKING:
  from .runtime import Runtime

logger = logging.getLogger(__name__)

Outcome = tuple[StopReason | None, Exception | None, bool, bool]
"""How an attempt ended: reason (`None` if it never ran), error, cleanup overrun,
and whether its run was abandoned."""


async def supervise(runtime: 'Runtime', task: Task):
  """Run attempts until the task finishes as `stopped` or `error`.

  Runs in its own asyncio task, with the current attempt in its context, so its
  logs land in the task's log. Stop requests cancel the run, not this loop.
  """
  recovering = False
  try:
    while True:
      await stored(runtime)  # a restart restores this task's last writes
      attempt = runtime.new_attempt(task, recovering=recovering)
      reason, error, overrun, abandoned = await run_attempt(runtime, attempt)
      task.stop_reason = reason
      record_error(task, error)
      if abandoned:
        # Never restart or recover while the abandoned run may still be running.
        return await finish(runtime, task, 'error')
      if task.stop_requested is not None or overrun:
        return await finish(runtime, task, 'stopped')
      if reason == 'dependency':
        recovering = True
        continue
      recovering = False
      policy = task.process.restart
      if policy.on == 'never' or (policy.on == 'error' and error is None):
        return await finish(runtime, task, 'stopped' if error is None else 'error')
      if ran_for(attempt) >= policy.reset_after:
        task.consecutive = 0
      # Checked before the delay: waiting can only expire past restarts.
      if exhausted(task):
        logger.error('restart budget exhausted')
        return await finish(runtime, task, 'error')
      runtime.set_status(task, 'starting')
      task.consecutive += 1
      if not await pause(task, policy.delay_before(task.consecutive)):
        return await finish(runtime, task, 'stopped')
      task.restarts.append(asyncio.get_running_loop().time())
  except asyncio.CancelledError:
    abandon(runtime, task)
    runtime.finish(task, 'stopped')
    raise
  except Exception as error:
    # A runtime fault or a failing constructor, outside the run and cleanup.
    logger.exception('supervisor failed')
    abandon(runtime, task)
    record_error(task, error)
    try:
      await stored(runtime)
    finally:  # even if cancelled meanwhile
      runtime.finish(task, 'error')


async def finish(runtime: 'Runtime', task: Task, status: Status, /):
  """`runtime.finish`, once the task's durable writes are stored: a purge or a
  start elsewhere then sees every one."""
  await stored(runtime)
  runtime.finish(task, status)


async def stored(runtime: 'Runtime', /):
  """Wait until every queued durable State write is stored; never raises."""
  try:
    await runtime.durable.flush()
  except Exception:
    logger.exception('durable States: waiting for queued writes failed')


def ran_for(attempt: Attempt, /) -> float:
  """Seconds the attempt's run lasted; 0 if it never ran."""
  if attempt.running_since is None:
    return 0.0
  return asyncio.get_running_loop().time() - attempt.running_since


def record_error(task: Task, error: BaseException | None, /):
  """Keep the latest attempt's error and traceback, or clear them."""
  if error is None:
    task.error = task.traceback = None
    return
  task.error = f'{type(error).__name__}: {error}'
  task.traceback = ''.join(traceback.format_exception(error)).rstrip()


def abandon(runtime: 'Runtime', task: Task):
  """Release the current attempt without cleanup: cancel its run, unbind it."""
  if (attempt := task.attempt) is None:
    return
  cancel_run(attempt)
  runtime.graph.ended(attempt)
  runtime.released(attempt)


async def run_attempt(runtime: 'Runtime', attempt: Attempt) -> Outcome:
  """Wait for requirements, run, then clean up; never raises for the task's own errors.

  A failed wait or plan ends the attempt as an error, without cleanup, and so
  does a `setup()` that raised or was cancelled.
  """
  task = attempt.task
  try:
    if not await wait_bound(runtime, attempt, runtime.waiting_timeout):
      return None, None, False, False
  except (TimeoutError, ControlError) as error:
    logger.error('%s', error)
    return 'error', error, False, False

  runtime.set_status(task, 'running')
  attempt.running_since = asyncio.get_running_loop().time()
  run = attempt.run = asyncio.create_task(attempt.instance.run(), name=attempt.label)
  abandoned = attempt.abandoned = asyncio.get_running_loop().create_future()
  # Not `await run`: a run that swallows its cancellation mustn't hold us (engine#41).
  await asyncio.wait({run, abandoned}, return_when=asyncio.FIRST_COMPLETED)
  error: Exception | None = None
  reason: StopReason = attempt.reason or 'requested'
  stuck = not run.done()
  if stuck:
    timeout = task.process.stop_timeout
    error = RuntimeError(f'run ignored cancellation for {timeout}s and was abandoned')
  elif not run.cancelled() and (exc := run.exception()) is not None:
    if not isinstance(exc, Exception):
      raise exc
    error = exc
    reason = attempt.reason or 'error'
    logger.error('run failed', exc_info=exc)

  runtime.left_running(attempt)
  overrun, cleanup_error = False, None
  if may_shut_down(attempt.instance):
    overrun, cleanup_error = await clean_up(attempt, reason)
  else:
    logger.info('setup() did not complete: no shutdown(%r)', reason)
  runtime.released(attempt)
  return reason, error or cleanup_error, overrun, stuck


async def wait_bound(runtime: 'Runtime', attempt: Attempt, timeout: float) -> bool:
  """Wait until every requirement holds, then bind them; `waiting` until they do.

  Before every check, inactive requirements are auto-started again
  (docs: concepts/requirements.md#auto-start-and-auto-stop): a dependency that ended, e.g. past
  its restart budget, comes back.

  Returns:
    `False` if the task was asked to stop first.

  Raises:
    TimeoutError: if requirements don't hold within `timeout` seconds.
    ControlError: if planning fails, e.g. `UnmetDependency` or `ParamsConflict`.
  """
  task = attempt.task
  loop = asyncio.get_running_loop()
  deadline = loop.time() + timeout
  while True:
    if task.stop_requested is not None:
      return False
    await runtime.replan(attempt)
    if task.stop_requested is not None:
      return False  # asked while a worker's replan waited for the coordinator
    changed = runtime.events.changed
    if (missing := runtime.graph.bind(attempt)) is None:
      return True
    if task.status != 'waiting':
      runtime.set_status(task, 'waiting')
    if (remaining := deadline - loop.time()) <= 0:
      raise TimeoutError(
        f'requirements did not hold within {timeout}s: {"; ".join(missing)}'
      )
    try:
      await asyncio.wait_for(changed.wait(), remaining)
    except TimeoutError:
      pass


async def clean_up(
  attempt: Attempt, reason: StopReason
) -> tuple[bool, Exception | None]:
  """Run `shutdown(reason)` within its budget, out of reach of stop requests.

  Returns:
    Whether it overran the budget, and the error it raised, if any.
  """
  attempt.cleaning = True
  budget = attempt.task.process.shutdown_timeout
  job = asyncio.create_task(
    attempt.instance.shutdown(reason), name=f'{attempt.label}:shutdown'
  )
  done, _ = await asyncio.wait({job}, timeout=budget)
  if not done:
    job.cancel()
    job.add_done_callback(consume)
    attempt.task.late_cleanup = job
    logger.error('shutdown(%r) overran its %ss budget', reason, budget)
    return True, None
  if job.cancelled():
    error: BaseException | None = RuntimeError('shutdown was cancelled')
  else:
    error = job.exception()
  if error is None:
    return False, None
  if not isinstance(error, Exception):
    raise error
  logger.error('shutdown(%r) failed', reason, exc_info=error)
  return False, error


async def pause(task: Task, delay: float) -> bool:
  """Wait `delay` seconds between attempts.

  Returns:
    `False` if the task was asked to stop meanwhile.
  """
  if task.stop_requested is not None:
    return False
  if delay <= 0:
    return True
  try:
    await asyncio.wait_for(task.stop_signal.wait(), delay)
    return False
  except TimeoutError:
    return True


def exhausted(task: Task) -> bool:
  """Whether either restart budget is used up (docs: concepts/supervision.md#restart-policy)."""
  policy = task.process.restart
  if policy.max_attempts is not None and task.policy_attempts >= policy.max_attempts:
    return True
  if (limit := policy.limit) is not None:
    horizon = asyncio.get_running_loop().time() - limit.within
    while task.restarts and task.restarts[0] <= horizon:
      task.restarts.popleft()
    if len(task.restarts) >= limit.max_restarts:
      return True
  return False


def consume(job: 'asyncio.Task[None]', /):
  """Retrieve a late cleanup's outcome so asyncio doesn't report it as unhandled."""
  if not job.cancelled():
    job.exception()
