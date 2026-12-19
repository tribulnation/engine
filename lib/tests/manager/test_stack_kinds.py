"""Class stacks through the manager: expansion on apply, resume and re-apply, blocked plans,
conversions, pause and delete without the class, the wire body and the store."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing_extensions import Any, ClassVar

import pydantic
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.engine import DesiredTask, Stack
from tribulnation.engine.config import DaemonConfig, EngineConfig, EngineSection
from tribulnation.engine.manager import Manager
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.stack_wire import StackReq
from tribulnation.engine.stacks.kinds import register

from test_stacks import (
  Feed,
  FeedParams,
  Hedger,
  HedgerParams,
  Maker,
  apply,
  make_manager,
  plan,
  reapplied,
  status,
  steps,
)


class PairParams(pydantic.BaseModel):
  market: str
  quote: bool = True


class Pair(Stack[PairParams], kind='pair'):
  """A feed, a hedger and, if quoting, a maker on one market."""

  scale: ClassVar[int] = 1
  """The hedger's size: a change of the class that keeps the params."""

  def tasks(self) -> list[DesiredTask]:
    market = self.params.market
    tasks = [
      DesiredTask(process='st-feed', id=market),
      DesiredTask(
        process='st-hedger', id=market, params={'market': market, 'size': self.scale}
      ),
    ]
    if self.params.quote:
      tasks.append(
        DesiredTask(process='st-maker', id=market, params={'market': market})
      )
    return tasks


class StrictPair(Stack[FeedParams], kind='pair'):
  """`Pair` after a deploy that its stored params don't validate against."""


Fixture = tuple[Manager, AsyncClient]

BTC = {'kind': 'pair', 'params': {'market': 'btc'}}


def kind_manager(path: Path, kind: type[Stack[Any]] = Pair, **stacks: Any) -> Manager:
  """The stack test manager, with this stack kind."""
  manager = make_manager(path, **stacks)
  register(manager.stacks.kinds, kind)
  return manager


@pytest_asyncio.fixture
async def api(tmp_path: Path) -> AsyncIterator[Fixture]:
  """A manager with the stack processes and `Pair`, and an HTTP client on its API."""
  async with kind_manager(tmp_path / 'engine.db') as manager:
    async with client_of(manager) as client:
      yield manager, client


def client_of(manager: Manager) -> AsyncClient:
  return AsyncClient(
    transport=ASGITransport(app=manager_api(manager)), base_url='http://test'
  )


@pytest.mark.asyncio
async def test_a_class_stack_is_expanded_and_stored_with_its_params(api: Fixture):
  manager, client = api
  body = await apply(client, 'btc', BTC)
  assert steps(body['plan']) == [
    ('create', 'st-feed/btc', 0),
    ('create', 'st-hedger/btc', 1),
    ('create', 'st-maker/btc', 2),
  ]
  spec = body['stack']['spec']
  assert (spec['kind'], spec['params']) == ('pair', {'market': 'btc'})
  assert status(manager, Maker, 'btc') == 'running'


@pytest.mark.asyncio
async def test_changed_params_re_expand(api: Fixture):
  manager, client = api
  await apply(client, 'btc', BTC)
  quiet = {**BTC, 'params': {'market': 'btc', 'quote': False}}
  planned = (await apply(client, 'btc', quiet))['plan']
  assert [s[0] for s in steps(planned)] == ['stop', 'unchanged', 'unchanged']
  assert manager.stacks.get('btc').spec.params == {'market': 'btc', 'quote': False}


@pytest.mark.asyncio
async def test_reapply_on_start_re_expands_or_fails_params_that_no_longer_validate(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  path = tmp_path / 'engine.db'
  async with kind_manager(path) as manager, client_of(manager) as client:
    await apply(client, 'btc', BTC)

  monkeypatch.setattr(Pair, 'scale', 2)
  async with kind_manager(path, reapply_on_start=True) as manager:
    await reapplied(manager)
    assert manager.stacks.get('btc').status == 'applied'
    info = manager.runtime.get(Hedger, 'btc')
    assert info is not None and info.params == HedgerParams(market='btc', size=2)

  async with kind_manager(path, StrictPair, reapply_on_start=True) as manager:
    await reapplied(manager)
    state = manager.stacks.get('btc')
    assert state.status == 'failed'
    assert state.reason == 'not re-applied on start: pair: invalid params: 1 error(s)'
    assert status(manager, Feed, 'btc') is None


@pytest.mark.asyncio
async def test_the_manager_loads_config_stacks(tmp_path: Path):
  manager = make_manager(tmp_path / 'engine.db')
  manager.config = EngineConfig(
    engine=EngineSection(stacks=['test_stack_kinds:Pair']),
    daemon=DaemonConfig(stacks=DaemonConfig.StacksConfig(ready_timeout=0.5)),
  )
  async with manager:
    assert manager.stacks.kinds == {'pair': Pair}


@pytest.mark.asyncio
async def test_a_failed_expansion_blocks_the_plan_and_stops_nothing(api: Fixture):
  manager, client = api
  bad = {'kind': 'pair', 'params': {'market': 'btc', 'sise': 1}}
  planned = await plan(client, 'btc', bad)
  assert [e['id'] for e in planned['errors']] == ['engine.invalid-stack-params']
  assert planned['steps'] == []

  await apply(client, 'btc', BTC)
  planned = await plan(client, 'btc', bad)
  assert {s['action'] for s in planned['steps']} == {'unchanged'}
  assert manager.stacks.get('btc').spec.params == {'market': 'btc'}


@pytest.mark.asyncio
async def test_pause_and_delete_work_without_the_class(api: Fixture):
  manager, client = api
  await apply(client, 'btc', BTC)
  manager.stacks.kinds.clear()

  pause = (await client.post('/api/stacks/btc/pause')).json()['plan']
  await client.post('/api/stacks/btc/pause', params={'confirm': pause['token']})
  assert status(manager, Maker, 'btc') == 'stopped'
  resume = (await client.post('/api/stacks/btc/resume')).json()['plan']
  assert [e['id'] for e in resume['errors']] == ['engine.unknown-kind']

  delete = (await client.delete('/api/stacks/btc')).json()['plan']
  await client.delete('/api/stacks/btc', params={'confirm': delete['token']})
  assert 'btc' not in manager.stacks.states


@pytest.mark.asyncio
async def test_a_plain_stack_converts_to_a_class_with_nothing_to_do(api: Fixture):
  _, client = api
  tasks = [
    {'process': 'st-feed', 'id': 'btc'},
    {'process': 'st-hedger', 'id': 'btc', 'params': {'market': 'btc'}},
    {'process': 'st-maker', 'id': 'btc', 'params': {'market': 'btc'}},
  ]
  await apply(client, 'btc', {'tasks': tasks})
  converted = await apply(client, 'btc', BTC)
  assert [s[0] for s in steps(converted['plan'])] == ['unchanged'] * 3


@pytest.mark.asyncio
async def test_tasks_never_replace_a_class_stack(api: Fixture):
  _, client = api
  await apply(client, 'btc', BTC)
  refused = await plan(client, 'btc', {'tasks': [{'process': 'st-feed', 'id': 'btc'}]})
  assert [e['id'] for e in refused['errors']] == ['engine.stack-kind-change']


def test_the_body_takes_kind_and_params_or_tasks():
  assert StackReq.model_validate({'kind': 'pair', 'params': {}}).kind == 'pair'
  for body in (
    {'kind': 'pair'},
    {'kind': 'pair', 'params': {}, 'tasks': [{'process': 'p', 'id': 'i'}]},
    {'tasks': [], 'taks': []},
  ):
    with pytest.raises(pydantic.ValidationError):
      StackReq.model_validate(body)


@pytest.mark.asyncio
async def test_stack_kinds_lists_each_kind_with_its_doc_and_schema(api: Fixture):
  manager, client = api

  class Bare(Stack[FeedParams], kind='bare'):
    def tasks(self) -> list[DesiredTask]:
      return []

  register(manager.stacks.kinds, Bare)
  kinds = (await client.get('/api/stack-kinds')).json()
  assert [(k['kind'], k['doc'], k['schema']) for k in kinds] == [
    ('bare', None, Bare.kind_schema()),
    ('pair', Pair.__doc__, Pair.kind_schema()),
  ]
