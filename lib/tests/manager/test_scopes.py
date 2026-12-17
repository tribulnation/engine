"""Scopes: a request with `X-TN-Scopes` reaches only the routes its scopes cover."""

from collections.abc import AsyncIterator
from typing_extensions import Any, cast

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.scopes import NEVER_PREFIXES, SCOPES, route_scope
from tribulnation.engine.process import BaseParams, Process
from tribulnation.engine.runtime import Runtime
from tribulnation.engine.sim.api import sim_router


class Params(BaseParams):
  market: str = 'm'


class Idle(Process[Params], name='idle'):
  async def run(self):
    pass


def app_routes(app: Any) -> set[tuple[str, str]]:
  """Every HTTP `/api` route of `app` as (method, path template), from its OpenAPI
  description, plus its websockets (`WS`), which OpenAPI leaves out."""
  paths = app.openapi()['paths']
  routes = {(m.upper(), path) for path, ops in paths.items() for m in ops}
  sockets = {('WS', '/api/ws'), ('WS', '/api/metrics/ws'), ('WS', '/api/sim/ws')}
  return {r for r in routes | sockets if r[1].startswith('/api')}


def manager(tmp_path) -> Manager:
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  return Manager(runtime, Store(tmp_path / 'engine.db')).register(Idle)


@pytest_asyncio.fixture
async def client(tmp_path) -> AsyncIterator[AsyncClient]:
  async with manager(tmp_path) as m:
    transport = ASGITransport(app=manager_api(m))
    async with AsyncClient(transport=transport, base_url='http://test') as c:
      yield c


def test_every_route_has_a_scope(tmp_path):
  """A new route must be added to `SCOPES` (else it is `never` through a door)."""
  routes = app_routes(manager_api(manager(tmp_path)))
  assert routes - {('WS', '/api/sim/ws')} == set(SCOPES)
  assert {route_scope(*r) for r in SCOPES} <= {'read', 'trade', 'never'}
  assert all(
    route_scope(m, path.replace('{', '').replace('}', '')) == SCOPES[m, path]
    for m, path in SCOPES
  )


def test_sim_routes_are_never(tmp_path):
  sim = cast(Any, object())
  routes = app_routes(manager_api(manager(tmp_path), sim=sim_router(sim)))
  sim_routes = {r for r in routes if r[1].startswith(NEVER_PREFIXES)}
  assert sim_routes
  assert {route_scope(*r) for r in sim_routes} == {'never'}


def test_writes_are_trade_or_never():
  for (method, path), scope in SCOPES.items():
    if method not in ('GET', 'WS'):
      assert scope != 'read', (method, path)


@pytest.mark.asyncio
async def test_no_header_reaches_everything(client: AsyncClient):
  assert (await client.get('/api/health')).status_code == 200
  assert (await client.put('/api/stacks/x', json={'tasks': []})).status_code == 200
  started = await client.post('/api/task/idle/a', json={'params': {}})
  assert started.status_code == 201


@pytest.mark.asyncio
async def test_read_reaches_reads_only(client: AsyncClient):
  read = {'X-TN-Scopes': 'read'}
  assert (await client.get('/api/health', headers=read)).status_code == 200
  assert (await client.head('/api/health', headers=read)).status_code in (200, 405)
  assert (await client.get('/api/stacks', headers=read)).status_code == 200
  refused = await client.put('/api/stacks/x', json={'tasks': []}, headers=read)
  assert refused.status_code == 403
  assert refused.json()['detail'] == "This route needs the 'trade' scope."
  assert (await client.post('/api/stacks/pause-all', headers=read)).status_code == 403


@pytest.mark.asyncio
async def test_trade_reaches_reads_and_stack_writes(client: AsyncClient):
  trade = {'X-TN-Scopes': 'trade'}
  assert (await client.get('/api/tasks', headers=trade)).status_code == 200
  planned = await client.put('/api/stacks/x', json={'tasks': []}, headers=trade)
  assert planned.status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
  ('method', 'path'),
  [
    ('POST', '/api/processes'),
    ('POST', '/api/task/idle/a'),
    ('POST', '/api/task/idle/a/restart'),
    ('DELETE', '/api/task/idle/a'),
    ('DELETE', '/api/task/idle/a/logs'),
    ('GET', '/api/debug/memory'),
  ],
)
async def test_never_routes_refuse_every_scope(
  client: AsyncClient, method: str, path: str
):
  for scopes in ('read', 'trade', 'read,trade,accounts'):
    response = await client.request(
      method, path, headers={'X-TN-Scopes': scopes}, json={}
    )
    assert response.status_code == 403, (method, path, scopes)
    assert 'front door' in response.json()['detail']


@pytest.mark.asyncio
async def test_unknown_or_empty_scopes_reach_nothing(client: AsyncClient):
  for scopes in ('', 'accounts', 'admin'):
    response = await client.get('/api/health', headers={'X-TN-Scopes': scopes})
    assert response.status_code == 403, scopes


def test_websocket_needs_read(tmp_path):
  m = manager(tmp_path)
  with TestClient(manager_api(m)) as http:
    portal = http.portal
    assert portal is not None
    portal.call(m.__aenter__)
    try:
      with pytest.raises(WebSocketDisconnect) as refused:
        with http.websocket_connect(
          '/api/ws', headers={'X-TN-Scopes': 'accounts'}
        ) as ws:
          ws.receive_json()
      assert refused.value.code == 1008
      with http.websocket_connect('/api/ws', headers={'X-TN-Scopes': 'read'}) as ws:
        assert ws.receive_json()['t'] == 'snapshot'
    finally:
      portal.call(m.__aexit__, None, None, None)
