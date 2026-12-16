"""Starting tasks across workers: planning, placement, moving running tasks to their group, spawning (docs: internals/workers.md#starting-across-workers)."""

from typing_extensions import TYPE_CHECKING, Any, Mapping, Sequence, TypeVar, cast
from functools import partial
import asyncio

from tribulnation.engine.process import (
  AlreadyRunning,
  BaseParams,
  ControlError,
  PlacementConflict,
  Process,
  TaskInfo,
)
from tribulnation.engine.runtime import Key, Task
from tribulnation.engine.runtime.control import Action, coerce_params
from tribulnation.engine.runtime.graph import Launch, resolve_targets
from tribulnation.engine.runtime.task import key_str

from .placement import Placement, placement
from .pool import Slot
from .stopping import stop_task

if TYPE_CHECKING:
  from .coordinator import Coordinator

ParamsT = TypeVar('ParamsT', bound=BaseParams)


async def launch(
  coordinator: 'Coordinator',
  process: type[Process[ParamsT]],
  id: str,
  params: BaseParams | Mapping[str, Any] | None,
  *,
  actor: str,
  action: Action,
  worker: int | None = None,
  moved: bool = False,
) -> TaskInfo[ParamsT]:
  """Check, plan, place and start a task with its auto-started dependencies.

  Everything from the checks to creating the records happens without
  yielding, so two concurrent starts can't both plan the same key. Running
  tasks that must move to join the new ones' colocation group are moved first,
  and the start planned again.

  Args:
    coordinator: The coordinator.
    process: The process to run.
    id: Task id.
    params: The params model, raw fields to validate, or `None` for defaults.
    actor: Who is acting, for attribution.
    action: The control action, `start` or `restart`.
    worker: Run it, and what it colocates with, on this worker.
    moved: Running tasks were moved for this start already.
  """
  if coordinator.closing:
    raise ControlError('the engine is shutting down')
  coordinator.register(process)
  validated = coerce_params(process, params)
  key = Key(process.name, id)
  ensure_free(coordinator, key)
  targets = resolve_targets(process, id, validated)
  launches = [*coordinator.graph.plan(process, key, targets), (process, key, validated)]
  for _, launch_key, _ in launches[:-1]:
    ensure_free(coordinator, launch_key)
  pins = {} if worker is None else {key: worker}
  placed = place(coordinator, key, launches, pins=pins)
  if placed.moves:
    await move(coordinator, key, placed.moves, again=moved)
    return await launch(
      coordinator,
      process,
      id,
      params,
      actor=actor,
      action=action,
      worker=worker,
      moved=True,
    )
  records = create(coordinator, launches, placed, explicit={key})
  for record in records[:-1]:
    coordinator.events.record('auto-start', record, key_str(key))
  task = records[-1]
  coordinator.events.record(action, task, actor)
  info = task.info()  # as just started, like `Runtime.start`
  await spawn(coordinator, records, root=task)
  return cast(TaskInfo[ParamsT], info)


async def replan(
  coordinator: 'Coordinator',
  slot: Slot,
  key: Key,
  launched: Sequence[Key],
  *,
  moved: bool = False,
) -> Sequence[Key]:
  """Auto-start the inactive requirements of a task's attempt (docs: concepts/requirements.md#auto-start-and-auto-stop).

  Returns:
    The keys started.

  Raises:
    ControlError: if planning or placement fails; the attempt then fails as an error.
  """
  task = coordinator.tasks.get(key)
  if (
    coordinator.closing
    or task is None
    or task.worker != slot.index
    or not task.active
    or task.stop_requested is not None
  ):
    return []
  launches = coordinator.graph.plan(task.process, key, task.targets, skip=set(launched))
  for _, launch_key, _ in launches:
    ensure_free(coordinator, launch_key)
  if not launches:
    return []
  placed = place(coordinator, key, launches)
  if placed.moves:
    await move(coordinator, key, placed.moves, again=moved)
    return await replan(coordinator, slot, key, launched, moved=True)
  records = create(coordinator, launches, placed, explicit=set())
  for record in records:
    coordinator.events.record('auto-start', record, key_str(key))
  await spawn(coordinator, records)
  return [record.key for record in records]


def ensure_free(coordinator: 'Coordinator', key: Key, /):
  """Raise `AlreadyRunning` unless `key` can start now."""
  task = coordinator.tasks.get(key)
  if task is not None and task.active:
    raise AlreadyRunning(f'{key_str(key)} is {task.status}')
  if (blocked := coordinator.blocked.get(key)) is not None:
    raise AlreadyRunning(f'{key_str(key)} {blocked[1]}')


def place(
  coordinator: 'Coordinator',
  root: Key,
  launches: Sequence[Launch],
  /,
  *,
  pins: Mapping[Key, int] | None = None,
) -> Placement:
  """Where tasks about to start go, and which running tasks must move first.

  Raises:
    PlacementConflict: if colocated tasks that can't move run on different workers.
    ControlError: if no worker is available.
  """
  resolved = [
    (key, resolve_targets(process, key.id, params)) for process, key, params in launches
  ]
  load = coordinator.pool.load()
  for task in coordinator.tasks.values():
    if task.active and task.worker in load:
      load[task.worker] += 1
  return placement(
    root,
    resolved,
    coordinator.tasks,
    load,
    pins=pins,
    movable=partial(movable, coordinator),
  )


def movable(coordinator: 'Coordinator', key: Key, /) -> bool:
  """Whether a running task may move to join a colocation group: nothing requires it."""
  task = coordinator.tasks.get(key)
  return (
    task is not None
    and task.active
    and task.stop_requested is None
    and not task.cascading
    and not coordinator.graph.needed(key)
  )


async def move(
  coordinator: 'Coordinator', root: Key, moves: Mapping[Key, int], /, *, again: bool
):
  """Restart running tasks on other workers, for `root`'s start to colocate with them.

  Each keeps its params and whether it was started explicitly; the restart is
  attributed to `root`.

  Raises:
    PlacementConflict: if moves are needed `again`: other tasks moved meanwhile.
  """
  if again:
    raise PlacementConflict(
      key_str(root), {key_str(key): worker for key, worker in moves.items()}
    )
  moving = [coordinator.tasks[key] for key in moves]
  coordinator.graph.reserved.update(moves)
  try:
    await asyncio.gather(
      *(stop_task(coordinator, task, 'requested') for task in moving)
    )
  finally:
    coordinator.graph.reserved.difference_update(moves)
  for old in moving:
    key = old.key
    ensure_free(coordinator, key)
    launch: Launch = (old.process, key, old.params)
    placed = place(coordinator, key, [launch], pins={key: moves[key]})
    explicit = {key} if old.explicit else set[Key]()
    [task] = create(coordinator, [launch], placed, explicit=explicit)
    coordinator.events.record('restart', task, key_str(root))
    await spawn(coordinator, [task], root=task)


def create(
  coordinator: 'Coordinator',
  launches: Sequence[Launch],
  placed: Placement,
  /,
  *,
  explicit: set[Key],
) -> Sequence[Task]:
  """Create the records of placed tasks about to start."""
  records: list[Task] = []
  for process, key, params in launches:
    targets = resolve_targets(process, key.id, params)
    task = Task(process, key.id, params, targets, key in explicit)
    task.worker = placed.workers[key]
    for _, target_key, _ in targets.values():
      if (target := coordinator.tasks.get(target_key)) is not None:
        target.grace = max(target.grace, process.restart.longest_delay)
        if target.unneeded is not None:
          target.unneeded.cancel()
          target.unneeded = None
    coordinator.tasks[key] = task
    coordinator.changed(task)
    records.append(task)
  return records


async def spawn(
  coordinator: 'Coordinator', records: Sequence[Task], /, *, root: Task | None = None
):
  """Start placed tasks on their workers; one that can't start ends as an error.

  Raises:
    Exception: what kept `root` from starting.
  """
  results = await asyncio.gather(
    *(spawn_one(coordinator, task) for task in records), return_exceptions=True
  )
  for task, result in zip(records, results):
    if isinstance(result, BaseException):
      coordinator.failed(task, result)
      if task is root:
        raise result


async def spawn_one(coordinator: 'Coordinator', task: Task, /):
  """Start one placed task on its worker."""
  slot = coordinator.pool.slots[cast(int, task.worker)]
  if slot.link is None:
    raise ControlError(f'worker {slot.index} is not available')
  await slot.link.request(
    'spawn', task.process.name, task.id, task.params, task.explicit
  )
