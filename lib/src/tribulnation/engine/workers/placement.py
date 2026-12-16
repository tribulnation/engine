"""Which worker each new task runs on: colocation groups first, then the least loaded worker (docs: concepts/workers.md#placement)."""

from typing_extensions import Callable, Mapping, Sequence
from collections import Counter
from dataclasses import dataclass, field

from tribulnation.engine.process import ControlError, PlacementConflict
from tribulnation.engine.runtime import Key, Task
from tribulnation.engine.runtime.task import Target, key_str


@dataclass(frozen=True)
class Placement:
  """Where tasks about to start go, and which running tasks must move to join them."""

  workers: dict[Key, int] = field(default_factory=dict)
  """The worker of each task about to start."""
  moves: dict[Key, int] = field(default_factory=dict)
  """Running tasks to restart on another worker first, with that worker."""


def placement(
  root: Key,
  launches: Sequence[tuple[Key, Mapping[str, Target]]],
  tasks: Mapping[Key, Task],
  load: Mapping[int, int],
  *,
  pins: Mapping[Key, int] | None = None,
  movable: Callable[[Key], bool] = lambda key: False,
) -> Placement:
  """A worker for every task about to start.

  A colocated requirement (`Handle.require(..., colocate=True)`) puts the
  dependent and its target on one worker. That is transitive, so the tasks
  about to start fall into groups, each with the running tasks it colocates
  with. A running task never moves on its own, so a group joined to running
  tasks goes to their worker. Only a running task that nothing requires yet,
  like a feed started before the strategy that reads it, may be moved there:
  restarting it disturbs no dependent. A group joined to no running task goes
  to the worker with the fewest active tasks, counting the ones placed before
  it, the lowest index on ties.

  Args:
    root: The task being started or planned for, to name in errors.
    launches: Each task about to start, with its resolved requirements, in
      launch order.
    tasks: The coordinator's records; the active ones are pinned to their worker.
    load: Active tasks on each available worker.
    pins: Workers asked for explicitly, by task about to start: its group goes there.
    movable: Whether a running task may be moved to join a group.

  Raises:
    PlacementConflict: if a group joins tasks that can't move from different
      workers, or a worker asked for and another.
    ControlError: if no worker is available, or a group's worker isn't.
  """
  new = {key for key, _ in launches}
  parent: dict[Key, Key] = {}

  def find(key: Key) -> Key:
    while (up := parent.setdefault(key, key)) != key:
      parent[key] = parent.setdefault(up, up)
      key = up
    return key

  def join(a: Key, b: Key):
    parent[find(a)] = find(b)

  for key, targets in launches:
    find(key)
    for requirement, target, _ in targets.values():
      if requirement.colocate:
        join(key, target)
  for task in tasks.values():
    if task.active and task.key not in new:
      for requirement, target, _ in task.targets.values():
        if requirement.colocate and target in new:
          join(task.key, target)

  groups: dict[Key, list[Key]] = {}
  for key in list(parent):
    groups.setdefault(find(key), []).append(key)
  counts = dict(load)
  result = Placement()
  for key, _ in launches:
    if key in result.workers:
      continue
    members = groups[find(key)]
    running = {
      member: task.worker
      for member in members
      if member not in new
      and (task := tasks.get(member)) is not None
      and task.active
      and task.worker is not None
    }
    fixed = {member: w for member, w in running.items() if not movable(member)}
    fixed.update({m: pins[m] for m in members if pins is not None and m in pins})
    if len(set(fixed.values())) > 1:
      raise PlacementConflict(
        key_str(root), {key_str(member): worker for member, worker in fixed.items()}
      )
    if fixed:
      worker = next(iter(fixed.values()))
    elif running:
      # Moving as few as possible, then the least loaded
      present = Counter(w for w in running.values() if w in counts)
      worker = min(
        present or counts, key=lambda w: (-present.get(w, 0), counts.get(w, 0), w)
      )
    elif counts:
      worker = min(counts, key=lambda w: (counts[w], w))
    else:
      raise ControlError(f'{key_str(root)}: no worker is available')
    if worker not in counts:
      raise ControlError(f'{key_str(root)}: worker {worker} is not available')
    for member in members:
      if member in new:
        result.workers[member] = worker
        counts[worker] += 1
      elif member in running and running[member] != worker:
        result.moves[member] = worker
  return result
