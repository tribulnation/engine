"""MCP at /mcp: tools wrap routes, with the routes' scopes, errors and confirm flow."""

from collections.abc import AsyncIterator
from typing_extensions import Any, cast

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

pytest.importorskip('mcp')

from tribulnation.engine.manager import Manager, Store  # noqa: E402
from tribulnation.engine.manager.api import manager_api  # noqa: E402
from tribulnation.engine.manager.mcp import TOOLS  # noqa: E402
from tribulnation.engine.manager.scopes import SCOPES, route_scope  # noqa: E402
from tribulnation.engine.process import BaseParams, Process  # noqa: E402
from tribulnation.engine.runtime import Runtime  # noqa: E402


class Params(BaseParams):
  market: str = 'm'


class Idle(Process[Params], name='idle'):
  async def run(self):
    pass


MCP_HEADERS = {'Accept': 'application/json, text/event-stream'}


@pytest_asyncio.fixture
async def client(tmp_path) -> AsyncIterator[AsyncClient]:
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  async with Manager(runtime, Store(tmp_path / 'engine.db')).register(Idle) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://127.0.0.1') as c:
      yield c


async def rpc(
  client: AsyncClient,
  method: str,
  params: dict[str, Any] | None = None,
  scopes: str | None = None,
) -> dict[str, Any]:
  headers = dict(MCP_HEADERS)
  if scopes is not None:
    headers['X-TN-Scopes'] = scopes
  body = {'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params or {}}
  response = await client.post('/mcp', json=body, headers=headers)
  assert response.status_code == 200, response.text
  return response.json()['result']


async def call(
  client: AsyncClient, tool: str, /, scopes: str | None = None, **arguments: Any
) -> dict[str, Any]:
  return await rpc(client, 'tools/call', {'name': tool, 'arguments': arguments}, scopes)


def test_every_tool_wraps_a_reachable_route():
  names = [t.name for t in TOOLS]
  assert len(names) == len(set(names))
  for tool in TOOLS:
    assert (tool.method, tool.path) in SCOPES, tool.name
    assert route_scope(tool.method, tool.path) != 'never', tool.name
    assert tool.writes == (route_scope(tool.method, tool.path) == 'trade'), tool.name


@pytest.mark.asyncio
async def test_initialize(client: AsyncClient):
  result = await rpc(
    client,
    'initialize',
    {
      'protocolVersion': '2025-06-18',
      'capabilities': {},
      'clientInfo': {'name': 'test', 'version': '0'},
    },
  )
  assert result['serverInfo']['name'] == 'tribulnation-engine'
  assert 'tools' in result['capabilities']


@pytest.mark.asyncio
async def test_list_tools_by_scope(client: AsyncClient):
  every = {t['name'] for t in (await rpc(client, 'tools/list'))['tools']}
  assert every == {t.name for t in TOOLS}
  read = {t['name'] for t in (await rpc(client, 'tools/list', scopes='read'))['tools']}
  assert read == {t.name for t in TOOLS if not t.writes}
  trade = {
    t['name'] for t in (await rpc(client, 'tools/list', scopes='trade'))['tools']
  }
  assert trade == every
  assert (await rpc(client, 'tools/list', scopes='accounts'))['tools'] == []


@pytest.mark.asyncio
async def test_input_schema_comes_from_the_route(client: AsyncClient):
  tools = {t['name']: t for t in (await rpc(client, 'tools/list'))['tools']}
  put = tools['put_stack']['inputSchema']
  assert put['required'] == ['name', 'body']
  assert set(put['properties']) == {'name', 'confirm', 'body'}
  assert put['properties']['body']['$ref'].startswith('#/$defs/')
  assert 'actor' not in tools['pause_all']['inputSchema']['properties']
  assert tools['list_stacks']['annotations']['readOnlyHint'] is True
  assert tools['delete_stack']['annotations']['destructiveHint'] is True


@pytest.mark.asyncio
async def test_read_tool_returns_the_route_json(client: AsyncClient):
  result = await call(client, 'get_health', scopes='read')
  assert result['isError'] is False
  assert result['structuredContent']['status'] == 'ok'
  listed = await call(client, 'list_stacks', scopes='read')
  assert listed['structuredContent'] == {'result': []}


@pytest.mark.asyncio
async def test_trade_tool_needs_trade(client: AsyncClient):
  refused = await call(client, 'put_stack', scopes='read', name='x', body={'tasks': []})
  assert refused['isError'] is True
  assert refused['structuredContent']['detail'] == "This route needs the 'trade' scope."


@pytest.mark.asyncio
async def test_plan_then_confirm_with_the_rest_token(client: AsyncClient):
  spec = {'tasks': [{'process': 'idle', 'id': 'a', 'params': {}}]}
  planned = await call(client, 'put_stack', scopes='trade', name='s', body=spec)
  assert planned['isError'] is False
  plan = planned['structuredContent']['plan']
  assert 'result' not in planned['structuredContent']
  stale = await call(
    client, 'put_stack', scopes='trade', name='s', body=spec, confirm='0' * 32
  )
  assert stale['isError'] is True
  applied = await call(
    client, 'put_stack', scopes='trade', name='s', body=spec, confirm=plan['token']
  )
  assert applied['isError'] is False, applied
  audit = await call(client, 'get_stack_audit', name='s')
  assert audit['structuredContent']['result'][0]['actor'] == 'mcp:local'


@pytest.mark.asyncio
async def test_direct_task_tools_act_and_are_audited(client: AsyncClient):
  tools = {
    t['name']: t for t in (await rpc(client, 'tools/list', scopes='trade'))['tools']
  }
  assert {'start_task', 'restart_task', 'stop_task', 'get_task_audit'} <= set(tools)
  assert 'no plan or confirm' in tools['start_task']['description']
  read = {t['name'] for t in (await rpc(client, 'tools/list', scopes='read'))['tools']}
  assert 'start_task' not in read and 'get_task_audit' in read
  started = await call(
    client, 'start_task', scopes='trade', process='idle', id='a', body={'params': {}}
  )
  assert started['isError'] is False, started
  stopped = await call(client, 'stop_task', scopes='trade', process='idle', id='a')
  assert stopped['isError'] is False, stopped
  audit = await call(client, 'get_task_audit', process='idle', id='a')
  entries = audit['structuredContent']['result']
  assert [(e['action'], e['actor']) for e in entries] == [
    ('stop', 'mcp:local'),
    ('start', 'mcp:local'),
  ]


@pytest.mark.asyncio
async def test_delete_stack_takes_release(client: AsyncClient):
  result = await call(client, 'delete_stack', scopes='trade', name='s', release=True)
  assert 'Unknown arguments' not in str(result['structuredContent'])


@pytest.mark.asyncio
async def test_logs_default_to_a_small_page(client: AsyncClient):
  result = await call(client, 'get_task_logs', process='idle', id='nope')
  assert result['isError'] is False
  assert result['structuredContent'] == {'result': []}


@pytest.mark.asyncio
@pytest.mark.parametrize('name', ['../metrics', '..', '.', '', 'a/b', '../../health'])
async def test_a_path_parameter_stays_in_its_route(client: AsyncClient, name: str):
  result = await call(client, 'get_stack', scopes='read', name=name)
  assert result['isError'] is True
  assert result['structuredContent']['detail'].startswith('name must be a name')


@pytest.mark.asyncio
async def test_a_path_parameter_is_escaped(client: AsyncClient):
  result = await call(client, 'get_stack', scopes='read', name='%2e%2e?x=1#y')
  assert result['isError'] is True
  assert 'metrics' not in result['structuredContent']['detail']
  assert result['structuredContent']['detail'] != 'name must be a name'


@pytest.mark.asyncio
async def test_unknown_arguments_are_refused(client: AsyncClient):
  result = await call(client, 'list_stacks', scopes='read', actor='me', limit=1)
  assert result['isError'] is True
  assert result['structuredContent']['detail'] == (
    'Unknown arguments for list_stacks: actor, limit'
  )


@pytest.mark.asyncio
async def test_unknown_tool(client: AsyncClient):
  result = await call(client, 'load_process', target='x:Y')
  assert result['isError'] is True


@pytest.mark.asyncio
async def test_without_the_extra_mcp_answers_501(
  client: AsyncClient, monkeypatch: pytest.MonkeyPatch
):
  from tribulnation.engine.manager.mcp import McpEndpoint

  transport = cast(Any, client._transport)
  endpoint = next(
    r.app for r in transport.app.routes if getattr(r, 'path', None) == '/mcp'
  )
  assert isinstance(endpoint, McpEndpoint)
  monkeypatch.setattr(endpoint, 'handler', None)
  response = await client.post('/mcp', json={}, headers=MCP_HEADERS)
  assert response.status_code == 501
  assert 'tribulnation-engine[mcp]' in response.text
