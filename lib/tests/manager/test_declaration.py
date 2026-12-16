"""What the manager exposes for the Graph page: `ProcessData.declaration` and `TaskData.targets` (docs: reference/cli.md#the-graph-json)."""

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing_extensions import Any, cast
import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.process import BaseParams, Handle, Process, State
from tribulnation.engine.runtime import Runtime

pytestmark = pytest.mark.asyncio

ROOT = Path(__file__).parents[2]
"""The manager's root: `lib/`."""


class FeedParams(BaseParams):
  """Params of `Feed`."""

  name: str = 'a'
  """The task id."""


class Feed(Process[FeedParams], name='decl-manager-feed'):
  """A feed keyed by its name."""

  live = State[bool](True)
  value = State[int](0)

  def task_id(self) -> str | None:
    """The `name` param."""
    return self.params.name

  async def run(self):
    await asyncio.Event().wait()


class WatcherParams(BaseParams):
  """Params of `Watcher`."""

  others: list[str] = []
  """Ids of the optional feeds."""


class Watcher(Process[WatcherParams], name='decl-manager-watcher'):
  """Follows feed `a` and, optionally, more."""

  @Handle.require(Feed, reads=[Feed.value], when=Feed.live, colocate=True)
  def feed(self) -> str:
    """Feed `a`."""
    return 'a'

  @Handle.require_all(Feed, reads=[Feed.value], optional=True)
  def more(self) -> dict[str, FeedParams]:
    """The optional feeds."""
    return {o: FeedParams(name=o) for o in self.params.others}

  @Process.loop(wake_on=[(feed, Feed.value)])
  async def follow(self):
    """Read the value."""
    self.feed.get(Feed.value)


@pytest_asyncio.fixture
async def client(tmp_path: Path) -> AsyncIterator[AsyncClient]:
  """An HTTP client on a manager with `Watcher` registered (and the feeds it requires)."""
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  manager = Manager(runtime, Store(tmp_path / 'engine.db'), root=ROOT)
  async with manager.register(Watcher):
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      yield client


async def until(condition: Callable[[], bool]):
  """Wait until a condition holds, failing after two seconds."""
  async with asyncio.timeout(2):
    while not condition():
      await asyncio.sleep(0.005)


async def test_every_process_carries_its_declaration(client: AsyncClient):
  processes = {p['name']: p for p in (await client.get('/api/processes')).json()}
  watcher = processes['decl-manager-watcher']
  declaration = watcher['declaration']
  assert (declaration['type'], declaration['file']) == (
    'Watcher',
    'tests/manager/test_declaration.py',
  )
  assert declaration['target'] == f'{__name__}:Watcher'
  assert [r['name'] for r in declaration['requires']] == ['feed', 'more']
  assert declaration['requires'][0]['reads'] == ['value']
  assert declaration['loops'][0]['wake'] == [{'require': 'feed', 'member': 'value'}]
  assert declaration['colocation'] == ['decl-manager-feed']
  assert watcher['description'] == 'Follows feed `a` and, optionally, more.'
  feed = processes['decl-manager-feed']['declaration']
  assert feed['id'] == 'self.params.name' and feed['colocation'] == [
    'decl-manager-watcher'
  ]


async def test_live_tasks_carry_their_targets(client: AsyncClient):
  resp = await client.post(
    '/api/task/decl-manager-watcher/w', json={'params': {'others': ['b', 'c']}}
  )
  assert resp.status_code == 201, resp.text
  assert resp.json()['targets'] == [
    {'requirement': 'feed', 'id': 'a', 'key': 'decl-manager-feed/a'},
    {'requirement': 'more', 'id': 'b', 'key': 'decl-manager-feed/b'},
    {'requirement': 'more', 'id': 'c', 'key': 'decl-manager-feed/c'},
  ]
  tasks = {t['key']: t for t in (await client.get('/api/tasks')).json()}
  assert len(tasks['decl-manager-watcher/w']['targets']) == 3
  assert 'targets' not in tasks['decl-manager-feed/a']


async def test_a_start_under_another_id_is_a_409(client: AsyncClient):
  resp = await client.post(
    '/api/task/decl-manager-feed/x', json={'params': {'name': 'y'}}
  )
  assert resp.status_code == 409
  assert "Feed.task_id() is 'y'" in resp.json()['detail']
