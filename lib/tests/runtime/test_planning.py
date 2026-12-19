"""Auto-start planning: requested params, conflicts, and re-planning (docs: concepts/requirements.md#auto-start-and-auto-stop)."""

from typing_extensions import Any
import asyncio

import pytest

from tribulnation.engine.process import (
  BaseParams,
  Handle,
  ParamsConflict,
  Process,
  RestartPolicy,
  State,
  Status,
  TaskInfo,
  UnmetDependency,
)
from tribulnation.engine.runtime import Key, Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

events: list[str] = []
failures: list[int] = []
"""Attempts of `Flaky` to fail at once, one per item."""
crash = asyncio.Event()


@pytest.fixture(autouse=True)
def reset():
  global crash
  events.clear()
  failures.clear()
  crash = asyncio.Event()


def status(runtime: Runtime, process: type[Process[Any]], id: str) -> str | None:
  """A task's status, if it exists."""
  info = runtime.get(process, id)
  return None if info is None else info.status


class FeedParams(BaseParams):
  listen: str


class Feed(Process[FeedParams], name='plan-feed'):
  """Not auto-startable on defaults: `listen` has none."""

  ready = State[bool](False)

  async def run(self):
    events.append(f'feed {self.id} {self.params.listen}')
    self.ready.set(True)
    await asyncio.Event().wait()


class QuoterParams(BaseParams):
  market: str


class Quoter(Process[QuoterParams], name='plan-quoter'):
  @Handle.require(Feed, when=Feed.ready)
  def feed(self) -> tuple[str, FeedParams]:
    return self.params.market, FeedParams(listen=self.params.market)

  async def run(self):
    events.append(f'quoter {self.id}')
    await asyncio.Event().wait()


async def test_requested_params_auto_start(runtime: Runtime, until: Until):
  actions: list[str] = []
  runtime.events.control_handlers.append(lambda a: actions.append(str(a)))
  await runtime.start(Quoter, 'q', QuoterParams(market='sol'))
  await until(lambda: 'quoter q' in events)
  feed = runtime.get(Feed, 'sol')
  assert feed is not None and feed.params == FeedParams(listen='sol')
  assert runtime.tasks[Key('plan-feed', 'sol')].explicit is False
  assert actions == [
    'auto-start plan-feed/sol by plan-quoter/q',
    'start plan-quoter/q by api',
  ]


async def test_equal_params_share_the_task(runtime: Runtime, until: Until):
  await runtime.start(Quoter, 'a', QuoterParams(market='sol'))
  await runtime.start(Quoter, 'b', QuoterParams(market='sol'))
  await until(lambda: {'quoter a', 'quoter b'} <= set(events))
  assert events.count('feed sol sol') == 1


async def test_conflict_with_an_active_task(runtime: Runtime):
  await runtime.start(Feed, 'sol', FeedParams(listen='other'))
  with pytest.raises(ParamsConflict) as caught:
    await runtime.start(Quoter, 'q', QuoterParams(market='sol'))
  assert caught.value.key == 'plan-feed/sol'
  assert caught.value.running == FeedParams(listen='other')
  assert caught.value.requested == FeedParams(listen='sol')
  assert "listen='other'" in str(caught.value) and "listen='sol'" in str(caught.value)
  assert runtime.get(Quoter, 'q') is None


class Split(Process[QuoterParams], name='plan-split'):
  """Asks for the same feed twice, with different params."""

  @Handle.require(Feed)
  def first(self) -> tuple[str, FeedParams]:
    return self.params.market, FeedParams(listen='a')

  @Handle.require(Feed)
  def second(self) -> tuple[str, FeedParams]:
    return self.params.market, FeedParams(listen='b')

  async def run(self):
    await asyncio.Event().wait()


async def test_conflict_within_one_plan(runtime: Runtime):
  with pytest.raises(ParamsConflict) as caught:
    await runtime.start(Split, 's', QuoterParams(market='sol'))
  assert caught.value.key == 'plan-feed/sol'
  assert (caught.value.running, caught.value.requested) == (
    FeedParams(listen='a'),
    FeedParams(listen='b'),
  )
  assert runtime.tasks == {}


class Mixed(Process[QuoterParams], name='plan-mixed'):
  """A plain id and requested params for the same feed: the plain id defers."""

  @Handle.require(Feed)
  def plain(self) -> str:
    return self.params.market

  @Handle.require(Quoter)
  def quoter(self) -> tuple[str, QuoterParams]:
    return self.params.market, QuoterParams(market=self.params.market)

  async def run(self):
    events.append(f'mixed {self.id}')
    await asyncio.Event().wait()


async def test_plain_ids_never_conflict(runtime: Runtime, until: Until):
  # `plan-feed/sol` is asked for by id here, and with params by the quoter.
  await runtime.start(Mixed, 'm', QuoterParams(market='sol'))
  await until(lambda: 'mixed m' in events)
  feed = runtime.get(Feed, 'sol')
  assert feed is not None and feed.params == FeedParams(listen='sol')


class Wrong(Process[QuoterParams], name='plan-wrong'):
  @Handle.require(Feed)
  def feed(self) -> tuple[str, QuoterParams]:
    return self.params.market, self.params

  async def run(self):
    await asyncio.Event().wait()


async def test_wrong_params_type_is_a_type_error(runtime: Runtime):
  with pytest.raises(TypeError, match='requested QuoterParams params for Feed'):
    await runtime.start(Wrong, 'w', QuoterParams(market='sol'))
  assert runtime.tasks == {}


class Flaky(Process[BaseParams], name='plan-flaky'):
  """Auto-startable, with two attempts per start."""

  restart = RestartPolicy(on='error', max_attempts=2)

  ready = State[bool](False)

  async def run(self):
    events.append('flaky run')
    if failures:
      failures.pop()
      raise RuntimeError('failing again')
    self.ready.set(True)
    await crash.wait()
    crash.clear()
    raise RuntimeError('crash')


class Client(Process[BaseParams], name='plan-client'):
  @Handle.require(Flaky, when=Flaky.ready)
  def flaky(self) -> str:
    return 'one'

  async def run(self):
    events.append('client run')
    await asyncio.Event().wait()


async def test_replanning_restarts_an_exhausted_dependency(
  runtime: Runtime, until: Until
):
  actions: list[str] = []
  runtime.events.control_handlers.append(lambda a: actions.append(str(a)))
  statuses: list[Status] = []

  def track(info: TaskInfo):
    if info.process == 'plan-flaky':
      statuses.append(info.status)

  runtime.events.change_handlers.append(track)
  await runtime.start(Client, 'c')
  await until(lambda: 'client run' in events)
  failures.append(1)  # the policy restart fails too: the budget is exhausted
  crash.set()
  await until(lambda: events.count('client run') == 2)
  assert 'error' in statuses
  flaky = runtime.get(Flaky, 'one')
  assert flaky is not None and (flaky.status, flaky.attempt) == ('running', 1)
  assert events.count('flaky run') == 3
  assert actions.count('auto-start plan-flaky/one by plan-client/c') == 2
  client = runtime.get(Client, 'c')
  assert client is not None and (client.status, client.attempt) == ('running', 2)


class Fragile(Process[FeedParams], name='plan-fragile'):
  """Not auto-startable; crashes on demand, with no restart."""

  async def run(self):
    await crash.wait()
    raise RuntimeError('crash')


class Dependent(Process[BaseParams], name='plan-dependent'):
  @Handle.require(Fragile)
  def fragile(self) -> str:
    return 'x'

  async def run(self):
    events.append('dependent run')
    await asyncio.Event().wait()


async def test_failed_replanning_fails_the_attempt(runtime: Runtime, until: Until):
  await runtime.start(Fragile, 'x', FeedParams(listen='x'))
  await runtime.start(Dependent, 'd')
  await until(lambda: 'dependent run' in events)
  crash.set()
  await until(lambda: status(runtime, Dependent, 'd') == 'error')
  info = runtime.get(Dependent, 'd')
  assert info is not None and info.attempt == 2
  assert (
    info.error
    == 'UnmetDependency: plan-dependent/d: unmet dependency on plan-fragile/x'
  )


class ById(Process[QuoterParams], name='plan-by-id'):
  """Requires the Feed of its own id, as a per-account service would."""

  @Handle.require(Feed)
  def feed(self) -> tuple[str, FeedParams]:
    return self.id, FeedParams(listen=self.params.market)

  async def run(self):
    await asyncio.Event().wait()


class ReadsTasks(Process[QuoterParams], name='plan-reads-tasks'):
  @Handle.require(Feed)
  def feed(self) -> str:
    return str(self.tasks)

  async def run(self):
    await asyncio.Event().wait()


async def test_key_functions_read_self_id(runtime: Runtime, until: Until):
  await runtime.start(ById, 'acct', QuoterParams(market='eth'))
  await until(lambda: 'feed acct eth' in events)


async def test_key_functions_read_nothing_else(runtime: Runtime):
  with pytest.raises(
    AttributeError, match="only read self.params and self.id; 'tasks'"
  ):
    await runtime.start(ReadsTasks, 'x', QuoterParams(market='eth'))


class PickyParams(BaseParams):
  market: str = 'sol'
  numeric: bool = False
  bare: bool = False
  """Require the feed by id only, so it can't be auto-started."""


class Picky(Process[PickyParams], name='plan-picky'):
  """Its key function returns an int, or a bare id, when asked to."""

  @Handle.require(Feed)
  def feed(self) -> Any:
    if self.params.numeric:
      return 1
    if self.params.bare:
      return self.params.market
    return self.params.market, FeedParams(listen=self.params.market)

  async def run(self):
    events.append(f'picky {self.id} {self.params.market}')
    await asyncio.Event().wait()


async def test_refused_restarts_leave_the_task_running(runtime: Runtime, until: Until):
  await runtime.start(Feed, 'eth', FeedParams(listen='other'))
  await runtime.start(Picky, 'p')
  await until(lambda: 'picky p sol' in events)
  with pytest.raises(TypeError, match='returned int, not a str id'):
    await runtime.restart(Picky, 'p', {'numeric': True})
  with pytest.raises(ParamsConflict):
    await runtime.restart(Picky, 'p', {'market': 'eth'})
  with pytest.raises(UnmetDependency, match='plan-feed/btc'):
    await runtime.restart(Picky, 'p', {'market': 'btc', 'bare': True})
  info = runtime.get(Picky, 'p')
  assert info is not None and info.status == 'running' and info.attempt == 1
  assert info.params == PickyParams()


async def test_restart_with_new_dependencies(runtime: Runtime, until: Until):
  await runtime.start(Picky, 'p')
  await until(lambda: 'picky p sol' in events)
  await runtime.restart(Picky, 'p', {'market': 'eth'})
  await until(lambda: 'picky p eth' in events)
  assert status(runtime, Feed, 'eth') == 'running'
