"""Requirements on a set of tasks, declared with `Handle.require_all` (docs: concepts/requirements.md#requirements-on-a-set-of-tasks)."""

from typing_extensions import Any
import asyncio

import pytest

from tribulnation.engine.manager.wire import process_data
from tribulnation.engine.process import (
  BaseParams,
  DependencyCycle,
  Handle,
  Members,
  ParamsConflict,
  Process,
  RequirementAll,
  RestartPolicy,
  State,
  StopReason,
  Unavailable,
  UnmetDependency,
)
from tribulnation.engine.runtime import Key, Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

events: list[str] = []
crashes: dict[str, asyncio.Event] = {}
"""Set to crash the book of one market."""


@pytest.fixture(autouse=True)
def reset_events():
  events.clear()
  crashes.clear()


class BookParams(BaseParams):
  market: str = ''
  live: bool = True
  """Whether it goes live on its own."""


class Book(Process[BookParams], name='all-book'):
  """One market's book; auto-startable, crashes on demand."""

  restart = RestartPolicy(on='error', delay=0.05)
  live = State[bool](False)
  attempt = State[int](0)

  async def run(self):
    events.append(f'book {self.id} {self.params.market}')
    self.attempt.set(events.count(f'book {self.id} {self.params.market}'))
    self.live.set(self.params.live)
    crash = crashes.setdefault(self.id, asyncio.Event())
    await crash.wait()
    crash.clear()
    raise RuntimeError('feed died')


class RouterParams(BaseParams):
  hedges: list[str]
  live: bool = True


class Router(Process[RouterParams], name='all-router'):
  """Hard-requires one live book per hedge market."""

  @Handle.require_all(Book, when=Book.live)
  def books(self) -> dict[str, BookParams]:
    return {m: BookParams(market=m, live=self.params.live) for m in self.params.hedges}

  async def run(self):
    events.append(f'router run {sorted(self.books)}')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'router shutdown {reason}')


class Lenient(Process[RouterParams], name='all-lenient'):
  """Optionally requires one book per hedge market."""

  @Handle.require_all(Book, when=Book.live, optional=True)
  def books(self) -> dict[str, BookParams]:
    return {m: BookParams(market=m, live=self.params.live) for m in self.params.hedges}

  async def run(self):
    events.append('lenient run')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'lenient shutdown {reason}')


class Plain(Process[RouterParams], name='all-plain'):
  """Lists plain ids, so every book takes its defaults."""

  @Handle.require_all(Book)
  def books(self) -> set[str]:
    return set(self.params.hedges)

  async def run(self):
    events.append('plain run')
    await asyncio.Event().wait()


def status(runtime: Runtime, name: str, id: str) -> str | None:
  """A task's status, if it exists."""
  task = runtime.tasks.get(Key(name, id))
  return None if task is None else task.status


def instance(runtime: Runtime, name: str, id: str) -> Any:
  """The current process instance of a task."""
  attempt = runtime.tasks[Key(name, id)].attempt
  assert attempt is not None
  return attempt.instance


def book_cell(runtime: Runtime, id: str, name: str) -> Any:
  """A State cell of the current attempt of `all-book/<id>`."""
  attempt = runtime.tasks[Key('all-book', id)].attempt
  assert attempt is not None
  return attempt.cells[name]


async def test_each_task_is_auto_started_with_its_params(
  runtime: Runtime, until: Until
):
  actions: list[str] = []
  runtime.events.control_handlers.append(lambda a: actions.append(str(a)))
  await runtime.start(Router, 'r', RouterParams(hedges=['eth', 'btc']))
  await until(lambda: "router run ['btc', 'eth']" in events)
  for market in ['eth', 'btc']:
    info = runtime.get(Book, market)
    assert info is not None and info.params == BookParams(market=market)
    assert runtime.tasks[Key('all-book', market)].explicit is False
  assert sorted(actions[:2]) == [
    'auto-start all-book/btc by all-router/r',
    'auto-start all-book/eth by all-router/r',
  ]
  assert actions[2:] == ['start all-router/r by api']


async def test_handles_are_a_read_only_mapping(runtime: Runtime, until: Until):
  await runtime.start(Router, 'r', RouterParams(hedges=['eth', 'btc', 'sol']))
  await until(lambda: status(runtime, 'all-router', 'r') == 'running')
  router = instance(runtime, 'all-router', 'r')
  assert set(router.books) == {'eth', 'btc', 'sol'}
  assert router.books is router.books
  for market, handle in router.books.items():
    assert handle.id == market
    assert handle.available
    assert handle.get(Book.attempt) == 1
  with pytest.raises(TypeError):
    router.books['eth'] = router.books['btc']
  assert isinstance(Router.books, RequirementAll)


async def test_plain_ids_auto_start_with_defaults(runtime: Runtime, until: Until):
  await runtime.start(Plain, 'p', RouterParams(hedges=['eth']))
  await until(lambda: 'plain run' in events)
  info = runtime.get(Book, 'eth')
  assert info is not None and info.params == BookParams()


async def test_empty_list_requires_nothing(runtime: Runtime, until: Until):
  await runtime.start(Router, 'r', RouterParams(hedges=[]))
  await until(lambda: 'router run []' in events)
  assert dict(instance(runtime, 'all-router', 'r').books) == {}
  assert [k for k in runtime.tasks if k.process == 'all-book'] == []


async def test_every_entry_is_a_precondition(runtime: Runtime, until: Until):
  await runtime.start(Router, 'r', RouterParams(hedges=['eth', 'btc'], live=False))
  await until(lambda: status(runtime, 'all-router', 'r') == 'waiting')
  await until(lambda: status(runtime, 'all-book', 'btc') == 'running')
  book_cell(runtime, 'eth', 'live').set(True)
  await asyncio.sleep(0.05)
  assert status(runtime, 'all-router', 'r') == 'waiting'
  book_cell(runtime, 'btc', 'live').set(True)
  await until(lambda: "router run ['btc', 'eth']" in events)


async def test_waiting_times_out_naming_the_entry(runtime: Runtime, until: Until):
  await runtime.start(Router, 'r', RouterParams(hedges=['eth', 'btc'], live=False))
  await until(lambda: status(runtime, 'all-book', 'btc') == 'running')
  book_cell(runtime, 'eth', 'live').set(True)
  await until(lambda: status(runtime, 'all-router', 'r') == 'error')
  info = runtime.get(Router, 'r')
  assert info is not None and info.error is not None
  assert 'all-book/btc is not ready' in info.error
  assert 'all-book/eth' not in info.error


async def test_losing_one_entry_stops_the_dependent(runtime: Runtime, until: Until):
  await runtime.start(Router, 'r', RouterParams(hedges=['eth', 'btc']))
  await until(lambda: "router run ['btc', 'eth']" in events)
  crashes['btc'].set()
  await until(lambda: 'router shutdown dependency' in events)
  await until(lambda: events.count("router run ['btc', 'eth']") == 2)
  router = instance(runtime, 'all-router', 'r')
  assert router.books['btc'].get(Book.attempt) == 2
  assert router.books['eth'].get(Book.attempt) == 1  # never restarted


async def test_when_false_on_one_entry_stops_the_dependent(
  runtime: Runtime, until: Until
):
  await runtime.start(Router, 'r', RouterParams(hedges=['eth', 'btc']))
  await until(lambda: "router run ['btc', 'eth']" in events)
  first = instance(runtime, 'all-router', 'r')
  book_cell(runtime, 'eth', 'live').set(False)
  await until(lambda: 'router shutdown dependency' in events)
  with pytest.raises(Unavailable):
    first.books['eth'].get(Book.attempt)
  await until(lambda: status(runtime, 'all-router', 'r') == 'waiting')
  book_cell(runtime, 'eth', 'live').set(True)
  await until(lambda: events.count("router run ['btc', 'eth']") == 2)


async def test_optional_entries_follow_their_targets(runtime: Runtime, until: Until):
  await runtime.start(Lenient, 'o', RouterParams(hedges=['eth', 'btc']))
  await until(lambda: 'lenient run' in events)
  lenient = instance(runtime, 'all-lenient', 'o')
  await until(lambda: all(h.available for h in lenient.books.values()))
  crashes['btc'].set()
  await until(lambda: not lenient.books['btc'].available)
  assert lenient.books['eth'].available
  with pytest.raises(Unavailable):
    lenient.books['btc'].get(Book.attempt)
  await until(lambda: lenient.books['btc'].available)
  assert lenient.books['btc'].get(Book.attempt) == 2  # rebound
  assert status(runtime, 'all-lenient', 'o') == 'running'
  assert 'lenient shutdown dependency' not in events


async def test_optional_entries_are_not_preconditions(runtime: Runtime, until: Until):
  await runtime.start(Lenient, 'o', RouterParams(hedges=['eth'], live=False))
  await until(lambda: 'lenient run' in events)
  lenient = instance(runtime, 'all-lenient', 'o')
  assert not lenient.books['eth'].available
  book_cell(runtime, 'eth', 'live').set(True)
  await until(lambda: lenient.books['eth'].available)


class NeedsVenue(BaseParams):
  venue: str


class Account(Process[NeedsVenue], name='all-account'):
  """Can't be auto-started: `venue` has no default."""

  async def run(self):
    await asyncio.Event().wait()


class Accounts(Process[RouterParams], name='all-accounts'):
  @Handle.require_all(Account)
  def accounts(self) -> frozenset[str]:
    return frozenset(self.params.hedges)

  async def run(self):
    await asyncio.Event().wait()


async def test_unmet_entries_are_all_named(runtime: Runtime):
  await runtime.start(Account, 'b', NeedsVenue(venue='x'))
  with pytest.raises(UnmetDependency) as caught:
    await runtime.start(Accounts, 'a', RouterParams(hedges=['c', 'b', 'a']))
  assert caught.value.missing == ['all-account/a', 'all-account/c']
  assert runtime.get(Accounts, 'a') is None


async def test_entry_params_conflict_with_an_active_task(runtime: Runtime):
  await runtime.start(Book, 'eth', BookParams(market='other'))
  with pytest.raises(ParamsConflict) as caught:
    await runtime.start(Router, 'r', RouterParams(hedges=['btc', 'eth']))
  assert caught.value.key == 'all-book/eth'
  assert runtime.get(Router, 'r') is None
  assert runtime.get(Book, 'btc') is None


class WrongParams(Process[RouterParams], name='all-wrong-params'):
  @Handle.require_all(Book)
  def books(self) -> Any:
    return {m: self.params for m in self.params.hedges}

  async def run(self):
    await asyncio.Event().wait()


async def test_wrong_params_type_is_a_type_error(runtime: Runtime):
  with pytest.raises(TypeError, match='requested RouterParams params for Book'):
    await runtime.start(WrongParams, 'w', RouterParams(hedges=['eth']))
  assert runtime.tasks == {}


unkeyed: list[object] = []
"""What `Unkeyed`'s key function returns: the only item."""


class Unkeyed(Process[RouterParams], name='all-unkeyed'):
  """Returns whatever a test puts in `unkeyed`."""

  @Handle.require_all(Book)
  def books(self) -> Any:
    return unkeyed[0]

  async def run(self):
    await asyncio.Event().wait()


@pytest.mark.parametrize(
  ('result', 'message'),
  [
    ('eth', 'returned str, not a set of ids or a mapping'),
    (['eth'], 'returned list, not a set of ids or a mapping'),
    ({1}, 'returned int, not a str id'),
    ({'eth': None}, "mapped 'eth' to None, not params"),
  ],
)
async def test_other_results_are_a_type_error(
  runtime: Runtime, result: object, message: str
):
  unkeyed[:] = [result]
  with pytest.raises(TypeError, match=message):
    await runtime.start(Unkeyed, 'u', RouterParams(hedges=['eth']))
  assert runtime.tasks == {}


class Tree(Process[RouterParams], name='all-tree'):
  """Requires its children, named by params; there may be none."""

  async def run(self):
    await asyncio.Event().wait()


def children(self: Tree) -> set[str]:
  """Key function: the children named by params."""
  return set(self.params.hedges)


# A class can't name itself in its own body, so the self-requirement is added after.
Tree.children = Handle.require_all(Tree)(children)  # type: ignore[attr-defined]
Tree.children.__set_name__(Tree, 'children')  # type: ignore[attr-defined]
Tree.members = Members.collect(Tree)


async def test_class_cycles_are_rejected_even_if_the_list_may_be_empty(
  runtime: Runtime,
):
  with pytest.raises(DependencyCycle) as caught:
    await runtime.start(Tree, 'root', RouterParams(hedges=[]))
  assert caught.value.cycle == ['all-tree', 'all-tree']


async def test_every_entry_counts_as_a_requirer(runtime: Runtime, until: Until):
  actions: list[str] = []
  runtime.events.control_handlers.append(lambda a: actions.append(str(a)))
  await runtime.start(Router, 'r', RouterParams(hedges=['eth', 'btc']))
  await until(lambda: status(runtime, 'all-router', 'r') == 'running')
  for market in ['eth', 'btc']:
    requirers = runtime.graph.requirers(Key('all-book', market))
    assert [t.key for t in requirers] == [Key('all-router', 'r')]
  await runtime.stop(Book, 'btc')
  assert 'stop all-router/r by api (requires all-book/btc)' in actions
  assert status(runtime, 'all-router', 'r') == 'stopped'
  await until(lambda: status(runtime, 'all-book', 'eth') == 'stopped')
  assert 'auto-stop all-book/eth by runtime' in actions


async def test_wire_marks_require_all():
  data = process_data(Router)
  assert data['requirements'] == [{'name': 'books', 'process': 'all-book', 'all': True}]
