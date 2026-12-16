"""Stopping tasks across workers: stop requests, cascading stops, auto-stop of unneeded tasks (docs: internals/workers.md#stops-and-loss)."""

from typing_extensions import TYPE_CHECKING, cast
from contextvars import Context
from functools import partial
import asyncio
import contextlib
import logging

from tribulnation.engine.process import StopReason
from tribulnation.engine.runtime import Key, Task
from tribulnation.engine.runtime.stopping import stop_layers
from tribulnation.engine.runtime.task import key_str

from .protocol import ConnectionLost

if TYPE_CHECKING:
  from .coordinator import Coordinator

logger = logging.getLogger(__name__)


async def stop_task(coordinator: 'Coordinator', task: Task, reason: StopReason, /):
  """Ask a task's worker to stop it, and wait until it finished.

  The worker reports the task's last status before answering, on the same
  connection. A task whose worker is gone ends with it, once its process exited.
  """
  if not task.active:
    return
  if task.stop_requested is None:
    task.stop_requested = reason
  if task.unneeded is not None and task.unneeded is not asyncio.current_task():
    task.unneeded.cancel()
  task.unneeded = None
  slot = coordinator.pool.slots[cast(int, task.worker)]
  if slot.link is not None:
    with contextlib.suppress(ConnectionLost):
      await slot.link.request('stop', task.key, reason)
  if task.active and slot.link is None:
    if slot.process is not None and slot.process.returncode is None:
      await slot.process.wait()
    coordinator.failed(task, ConnectionLost(f'worker {slot.index} is gone'))
  elif task.active:
    logger.error(
      '%s: worker %d stopped it without saying', key_str(task.key), slot.index
    )
    coordinator.failed(task, RuntimeError(f'worker {slot.index} lost track of it'))


async def cascade(coordinator: 'Coordinator', task: Task, actor: str, /):
  """Body of an explicit stop: stop `task`'s dependents first, on every worker, then `task`.

  Every task involved is marked `cascading`, so none is auto-stopped meanwhile
  when its last dependent finishes.
  """
  dependents = coordinator.graph.requirers(task.key)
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
    coordinator.events.record('stop', dependent, actor, cause=key_str(cause))

  stop = partial(stop_task, coordinator)
  await stop_layers(None, dependents, 'requested', announce=announce, stop=stop)
  await stop_task(coordinator, task, 'requested')


def finished(coordinator: 'Coordinator', task: Task, /):
  """A task finished: auto-stop what it required, once nothing else does."""
  for _, target_key, _ in task.targets.values():
    schedule_unneeded(coordinator, target_key)


def schedule_unneeded(coordinator: 'Coordinator', key: Key, /):
  """Stop an auto-started task after its grace period, if nothing requires it."""
  task = coordinator.tasks.get(key)
  if (
    coordinator.closing
    or task is None
    or task.explicit
    or task.cascading
    or not task.active
    or task.unneeded is not None
    or coordinator.graph.needed(key)
  ):
    return
  own = task.process.unneeded_grace
  grace = max(coordinator.auto_stop_grace if own is None else own, task.grace)
  task.unneeded = asyncio.create_task(
    stop_unneeded(coordinator, task, grace),
    name=f'{key_str(key)}:unneeded',
    context=Context(),
  )


async def stop_unneeded(coordinator: 'Coordinator', task: Task, grace: float, /):
  """Body of the pending auto-stop."""
  await asyncio.sleep(grace)
  if coordinator.closing or not task.active or coordinator.graph.needed(task.key):
    task.unneeded = None
    return
  coordinator.events.record('auto-stop', task, 'runtime')
  await stop_task(coordinator, task, 'requested')
