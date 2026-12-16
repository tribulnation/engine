"""Stack client and CLI helpers: plan, confirm, conflicts, class stacks, the
version gate, and stack files."""

from pathlib import Path
import json

import httpx
import pytest
from typed_core import HttpClient

from tribulnation.engine import TradingEngine
from tribulnation.engine.cli.stack import load_spec
from tribulnation.engine.client import (
  ClassStacksUnsupported,
  PlanConflict,
  StackClient,
)
from tribulnation.engine.manager import Manager
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.stacks.model import DesiredTask, StackSpec

from test_stacks import Feed, Maker, make_manager, status
from test_stack_kinds import Pair, kind_manager


SPEC = StackSpec(name='eth', tasks=(DesiredTask(process='st-feed', id='eth'),))


@pytest.mark.asyncio
async def test_client_plans_applies_and_reports_conflicts(tmp_path):
  async with make_manager(tmp_path / 'engine.db') as manager:
    transport = httpx.ASGITransport(app=manager_api(manager))
    http = HttpClient(_client=httpx.AsyncClient(transport=transport))
    async with StackClient('http://test', http, actor='bot') as client:
      planned = await client.put(SPEC)
      assert [s.action for s in planned['plan'].steps] == ['create']
      with pytest.raises(PlanConflict) as conflict:
        await client.put(SPEC, confirm='stale')
      assert conflict.value.reason == 'changed'
      assert conflict.value.response['plan'].token == planned['plan'].token

      applied = await client.put(SPEC, confirm=planned['plan'].token)
      assert applied['result'].ok  # type: ignore[union-attr]
      assert status(manager, Feed, 'eth') == 'running'
      assert [s.status for s in await client.list()] == ['applied']
      pausing = await client.pause('eth')
      assert pausing['plan'].pause
      assert [s.key for s in pausing['plan'].steps] == ['st-feed/eth']
      paused = await client.pause('eth', confirm=pausing['plan'].token)
      assert paused['stack'].reason == 'paused by bot'  # type: ignore[typeddict-item]
      assert status(manager, Feed, 'eth') == 'stopped'
      resumed = await client.resume('eth')
      assert [s.action for s in resumed['plan'].actions] == ['create']

      removal = await client.delete('eth')
      assert removal['plan'].blocked is False
      deleted = await client.delete('eth', confirm=removal['plan'].token)
      assert deleted['result'].ok  # type: ignore[union-attr]
      assert (await client.audit('eth'))[0].actor == 'bot'


@pytest.mark.asyncio
async def test_client_reports_engine_errors_as_a_blocked_conflict(tmp_path):
  async with make_manager(tmp_path / 'engine.db') as manager:
    transport = httpx.ASGITransport(app=manager_api(manager))
    http = HttpClient(_client=httpx.AsyncClient(transport=transport))
    async with StackClient('http://test', http, actor='bot') as client:
      spec = StackSpec(name='bad', tasks=(DesiredTask(process='nope', id='x'),))
      planned = await client.put(spec)
      plan = planned['plan']
      assert plan.blocked
      assert [f.id for f in plan.errors] == ['engine.unknown-process']
      with pytest.raises(PlanConflict) as conflict:
        await client.put(spec, confirm=plan.token)
      assert conflict.value.reason == 'blocked'
      assert conflict.value.response['plan'].errors == plan.errors


def test_stack_files_load_from_toml_and_json(tmp_path: Path):
  toml = tmp_path / 'btc.toml'
  toml.write_text(
    'name = "btc"\nowner = "desk"\n[labels]\ncoin = "btc"\n'
    '[[tasks]]\nprocess = "st-hedger"\nid = "btc"\n'
    '[tasks.params]\nmarket = "btc"\nsize = 2\n'
  )
  spec = load_spec(toml, None)
  assert (spec.name, spec.owner, spec.labels) == ('btc', 'desk', {'coin': 'btc'})
  assert spec.tasks == (
    DesiredTask(process='st-hedger', id='btc', params={'market': 'btc', 'size': 2}),
  )

  plain = tmp_path / 'stack.json'
  plain.write_text('{"tasks": [{"process": "st-feed", "id": "a"}]}')
  assert load_spec(plain, 'renamed').name == 'renamed'


def client_of(manager: Manager) -> StackClient:
  """A stack client on a manager's API, as `bot`."""
  transport = httpx.ASGITransport(app=manager_api(manager))
  http = HttpClient(_client=httpx.AsyncClient(transport=transport))
  return StackClient('http://test', http, actor='bot')


@pytest.mark.asyncio
async def test_client_plans_and_applies_a_class_stack(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  async with (
    kind_manager(tmp_path / 'engine.db') as manager,
    client_of(manager) as client,
  ):
    assert [k['kind'] for k in await client.kinds()] == ['pair']
    plan = await client.plan('btc', kind='pair', params={'market': 'btc'}, owner='desk')
    assert (await client.apply(plan))['result'].ok  # type: ignore[union-attr]
    stored = (await client.get('btc')).spec
    assert (stored.kind, stored.params, stored.owner) == (
      'pair',
      {'market': 'btc'},
      'desk',
    )
    assert status(manager, Maker, 'btc') == 'running'

    # A plan that changed since is a conflict; the stale plan isn't applied.
    quiet = await client.plan(
      'btc', kind='pair', params={'market': 'btc', 'quote': False}
    )
    monkeypatch.setattr(Pair, 'scale', 2)
    with pytest.raises(PlanConflict, match='changed'):
      await client.apply(quiet)
    assert status(manager, Maker, 'btc') == 'running'

    # put sends a class spec as its kind and params.
    replanned = await client.put(stored)
    assert [s.action for s in replanned['plan'].steps] == [
      'unchanged',
      'restart',
      'unchanged',
    ]



@pytest.mark.asyncio
async def test_client_refuses_a_blocked_plan_before_sending(tmp_path: Path):
  async with (
    kind_manager(tmp_path / 'engine.db') as manager,
    client_of(manager) as client,
  ):
    plan = await client.plan('btc', kind='pair', params={'market': 'btc', 'sise': 1})
    sent: list[httpx.Request] = []
    client.http = engine([], sent)
    with pytest.raises(PlanConflict, match='blocked: engine.invalid-stack-params'):
      await client.apply(plan)
    assert sent == []


def engine(responses: list[httpx.Response], sent: list[httpx.Request]) -> HttpClient:
  """An HTTP client whose `/openapi.json` answers with each of `responses` in
  turn, and that has no `/api/stack-kinds`."""
  plan = {'stack': 'btc', 'token': 't', 'steps': []}

  def handle(request: httpx.Request) -> httpx.Response:
    sent.append(request)
    if request.url.path == '/openapi.json':
      return responses.pop(0)
    if request.url.path == '/api/stack-kinds':
      return httpx.Response(404)
    return httpx.Response(200, json={'plan': plan})

  return HttpClient(_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))


def openapi(*fields: str) -> httpx.Response:
  """An OpenAPI schema whose `StackReq` has these fields."""
  schema = {'StackReq': {'properties': dict.fromkeys(fields, {})}}
  return httpx.Response(200, json={'components': {'schemas': schema}})


@pytest.mark.asyncio
async def test_client_sends_kinds_only_to_an_engine_that_takes_them():
  sent: list[httpx.Request] = []
  async with StackClient('http://old', engine([openapi('tasks')], sent)) as client:
    with pytest.raises(ClassStacksUnsupported, match='engine 0.13.0 or newer'):
      await client.plan('btc', kind='pair', params={'market': 'btc'})
    assert [r.url.path for r in sent] == ['/openapi.json']
    with pytest.raises(ClassStacksUnsupported, match='engine 0.13.0 or newer'):
      await client.kinds()

    # Plain stacks still go through, without kind or params in the body.
    await client.plan('btc', tasks=[DesiredTask(process='st-feed', id='btc')])
    assert sorted(json.loads(sent[-1].content)) == [
      'description',
      'labels',
      'owner',
      'tasks',
    ]


@pytest.mark.asyncio
async def test_the_version_gate_keeps_only_a_definite_answer():
  sent: list[httpx.Request] = []
  responses = [
    httpx.Response(503, text='restarting'),
    httpx.Response(200, text='<html>proxy</html>'),
    openapi('tasks', 'kind'),
  ]
  async with StackClient('http://new', engine(responses, sent)) as client:
    with pytest.raises(httpx.HTTPStatusError):
      await client.plan('btc', kind='pair', params={})
    with pytest.raises(ClassStacksUnsupported, match='not JSON'):
      await client.plan('btc', kind='pair', params={})
    for _ in range(2):
      await client.plan('btc', kind='pair', params={})
    assert [r.url.path for r in sent] == ['/openapi.json'] * 3 + ['/api/stacks/btc'] * 2

  sent.clear()
  async with StackClient('http://bare', engine([httpx.Response(404)], sent)) as client:
    for _ in range(2):
      with pytest.raises(ClassStacksUnsupported, match='engine 0.13.0 or newer'):
        await client.plan('btc', kind='pair', params={})
    assert [r.url.path for r in sent] == ['/openapi.json']


def test_the_engine_client_has_a_stack_client():
  trading = TradingEngine.at('ws://localhost:3121')
  assert trading.stacks.url == 'http://localhost:3121'
