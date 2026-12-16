"""Placement: colocation groups, running tasks pin their group, least loaded otherwise (docs: concepts/workers.md#placement)."""

from typing_extensions import Any

import pytest

from tribulnation.engine.process import (
  BaseParams,
  ControlError,
  Handle,
  PlacementConflict,
  Process,
)
from tribulnation.engine.runtime import Key, Task
from tribulnation.engine.runtime.graph import resolve_targets
from tribulnation.engine.workers import placement


def workers_of(*args: Any, **kwargs: Any) -> dict[Key, int]:
  """The workers of the tasks about to start, checking no running task moves."""
  result = placement(*args, **kwargs)
  assert not result.moves
  return result.workers


class Book(Process[BaseParams]):
  async def run(self): ...


class Hedger(Process[BaseParams]):
  @Handle.require(Book, colocate=True)
  def book(self) -> str:
    return self.id

  async def run(self): ...


class Collateral(Process[BaseParams]):
  async def run(self): ...


class Maker(Process[BaseParams]):
  @Handle.require(Hedger, colocate=True)
  def hedger(self) -> str:
    return self.id

  @Handle.require(Collateral)
  def collateral(self) -> str:
    return 'main'

  async def run(self): ...


class Pair(Process[BaseParams]):
  """Colocates two books, given as `a+b` in its id."""

  @Handle.require(Book, colocate=True)
  def first(self) -> str:
    return self.id.split('+')[0]

  @Handle.require(Book, colocate=True)
  def second(self) -> str:
    return self.id.split('+')[1]

  async def run(self): ...


def launch(process: type[Process[Any]], id: str) -> tuple[Key, Any]:
  return Key(process.name, id), resolve_targets(process, id, BaseParams())


def running(process: type[Process[Any]], id: str, worker: int) -> Task:
  task = Task(
    process, id, BaseParams(), resolve_targets(process, id, BaseParams()), True
  )
  task.status, task.worker = 'running', worker
  return task


def maker_launches(id: str) -> list[tuple[Key, Any]]:
  """A maker's start, deepest first: its book, hedger and collateral, then itself."""
  return [
    launch(Book, id),
    launch(Hedger, id),
    launch(Collateral, 'main'),
    launch(Maker, id),
  ]


def test_colocated_requirements_share_a_worker_transitively():
  placed = workers_of(Key('maker', 'btc'), maker_launches('btc'), {}, {0: 0, 1: 0})

  assert placed[Key('book', 'btc')] == placed[Key('hedger', 'btc')]
  assert placed[Key('hedger', 'btc')] == placed[Key('maker', 'btc')]


def test_groups_go_to_the_least_loaded_worker():
  placed = workers_of(Key('maker', 'btc'), maker_launches('btc'), {}, {0: 0, 1: 0})

  # The book group is placed first, on worker 0; the collateral is alone, so
  # it goes to worker 1, which then has fewer tasks.
  assert placed[Key('maker', 'btc')] == 0
  assert placed[Key('collateral', 'main')] == 1


def test_counts_include_the_load_of_running_tasks():
  placed = workers_of(Key('maker', 'btc'), maker_launches('btc'), {}, {0: 5, 1: 1})

  # The book group takes worker 1 to 4 tasks, still fewer than worker 0's 5.
  assert placed[Key('maker', 'btc')] == 1
  assert placed[Key('collateral', 'main')] == 1


def test_running_colocated_target_pins_the_new_dependent():
  tasks = {Key('book', 'btc'): running(Book, 'btc', 1)}

  placed = workers_of(
    Key('hedger', 'btc'), [launch(Hedger, 'btc')], tasks, {0: 0, 1: 9}
  )

  assert placed == {Key('hedger', 'btc'): 1}


def test_running_colocated_dependent_pins_its_restarted_target():
  # The hedger runs, waiting for its book, which is started again.
  tasks = {Key('hedger', 'btc'): running(Hedger, 'btc', 1)}

  placed = workers_of(Key('hedger', 'btc'), [launch(Book, 'btc')], tasks, {0: 0, 1: 9})

  assert placed == {Key('book', 'btc'): 1}


def test_tasks_not_colocated_are_placed_alone():
  tasks = {Key('collateral', 'main'): running(Collateral, 'main', 1)}

  placed = workers_of(
    Key('maker', 'eth'),
    [launch(Book, 'eth'), launch(Hedger, 'eth'), launch(Maker, 'eth')],
    tasks,
    {0: 0, 1: 1},
  )

  assert set(placed.values()) == {0}


def test_joining_tasks_running_on_different_workers_is_a_conflict():
  tasks = {
    Key('book', 'a'): running(Book, 'a', 0),
    Key('book', 'b'): running(Book, 'b', 1),
  }

  with pytest.raises(PlacementConflict) as caught:
    workers_of(Key('pair', 'a+b'), [launch(Pair, 'a+b')], tasks, {0: 1, 1: 1})

  assert caught.value.workers == {'book/a': 0, 'book/b': 1}
  assert 'pair/a+b' in str(caught.value)


def test_pins_place_the_whole_group():
  placed = workers_of(
    Key('maker', 'btc'),
    maker_launches('btc'),
    {},
    {0: 0, 1: 0},
    pins={Key('maker', 'btc'): 1},
  )

  assert placed[Key('book', 'btc')] == 1
  assert placed[Key('maker', 'btc')] == 1


def test_a_pin_against_a_running_group_is_a_conflict():
  tasks = {Key('book', 'btc'): running(Book, 'btc', 0)}

  with pytest.raises(PlacementConflict):
    workers_of(
      Key('hedger', 'btc'),
      [launch(Hedger, 'btc')],
      tasks,
      {0: 1, 1: 0},
      pins={Key('hedger', 'btc'): 1},
    )


def test_finished_tasks_pin_nothing():
  book = running(Book, 'btc', 0)
  book.status = 'error'

  placed = workers_of(
    Key('hedger', 'btc'),
    [launch(Book, 'btc'), launch(Hedger, 'btc')],
    {Key('book', 'btc'): book},
    {0: 3, 1: 0},
  )

  assert set(placed.values()) == {1}


def test_without_workers_nothing_is_placed():
  with pytest.raises(ControlError, match='no worker'):
    workers_of(Key('book', 'btc'), [launch(Book, 'btc')], {}, {})


def test_a_group_whose_worker_is_gone_cannot_start():
  tasks = {Key('book', 'btc'): running(Book, 'btc', 1)}

  with pytest.raises(ControlError, match='worker 1 is not available'):
    workers_of(Key('hedger', 'btc'), [launch(Hedger, 'btc')], tasks, {0: 0})


def test_a_running_task_nothing_requires_moves_to_its_group():
  tasks = {
    Key('book', 'a'): running(Book, 'a', 0),
    Key('book', 'b'): running(Book, 'b', 1),
  }

  result = placement(
    Key('pair', 'a+b'),
    [launch(Pair, 'a+b')],
    tasks,
    {0: 1, 1: 1},
    movable=lambda key: key == Key('book', 'b'),
  )

  assert result.workers == {Key('pair', 'a+b'): 0}
  assert result.moves == {Key('book', 'b'): 0}


def test_movable_tasks_alone_go_where_most_of_them_are():
  tasks = {
    Key('book', 'a'): running(Book, 'a', 1),
    Key('book', 'b'): running(Book, 'b', 1),
  }

  result = placement(
    Key('pair', 'a+b'),
    [launch(Pair, 'a+b')],
    tasks,
    {0: 0, 1: 2},
    movable=lambda key: True,
  )

  assert result.workers == {Key('pair', 'a+b'): 1}
  assert result.moves == {}


def test_a_pin_moves_movable_tasks():
  tasks = {Key('book', 'btc'): running(Book, 'btc', 0)}

  result = placement(
    Key('hedger', 'btc'),
    [launch(Hedger, 'btc')],
    tasks,
    {0: 1, 1: 0},
    pins={Key('hedger', 'btc'): 1},
    movable=lambda key: True,
  )

  assert result.workers == {Key('hedger', 'btc'): 1}
  assert result.moves == {Key('book', 'btc'): 1}
