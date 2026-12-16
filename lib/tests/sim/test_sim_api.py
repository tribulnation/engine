"""The `/api/sim` routes and websocket over a manager on the sim, and their absence without the sim."""

from typing_extensions import Any, AsyncIterator, Callable
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.runtime import Runtime
from tribulnation.engine.sim import SimMarkets
from tribulnation.engine.sim.api import sim_router
from tribulnation.engine.sim.config import ChecksConfig
from tribulnation.engine.sim.events import Killed
from tribulnation.engine.sim.panel import SimPanel

from sim_helpers import config
from sim_procs import Quoter

M = 'a:perp:BTC'
Fixture = tuple[SimMarkets, Manager, AsyncClient]


def build(tmp_path: Path) -> tuple[SimMarkets, SimPanel, Manager]:
  """A sim over accounts `a` and `b`, its panel, and a manager with the toy quoter, none entered."""
  sim = SimMarkets(config())
  runtime = Runtime(sim, waiting_timeout=1.0, auto_stop_grace=0.05)
  panel = SimPanel(sim, runtime, checks=ChecksConfig(), source='engine.sim.toml')
  manager = Manager(runtime, Store(tmp_path / 'engine.db')).register(Quoter)
  return sim, panel, manager


@asynccontextmanager
async def entered(
  sim: SimMarkets, panel: SimPanel, manager: Manager
) -> AsyncIterator[None]:
  """The sim, then the panel, then the manager, as `tn engine sim` enters them."""
  async with sim, panel, manager:
    yield


@pytest_asyncio.fixture
async def api(tmp_path: Path) -> AsyncIterator[Fixture]:
  """A manager on the sim with the sim routes, and an HTTP client on its API."""
  sim, panel, manager = build(tmp_path)
  async with entered(sim, panel, manager):
    app = manager_api(manager, sim=sim_router(panel))
    async with AsyncClient(
      transport=ASGITransport(app=app), base_url='http://test'
    ) as client:
      yield sim, manager, client


async def until(condition: Callable[[], bool]):
  """Wait until a condition holds, failing after three seconds."""
  async with asyncio.timeout(3):
    while not condition():
      await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_health_and_snapshot(api: Fixture):
  """Health reports the sim; the snapshot carries info, state, checks and events."""
  _, _, client = api
  assert (await client.get('/api/health')).json()['sim'] is True
  snapshot = (await client.get('/api/sim')).json()
  assert set(snapshot) == {'t', 'info', 'state', 'checks', 'events', 'last_seq'}
  assert snapshot['t'] == 'sim_snapshot'
  assert snapshot['info']['source'] == 'engine.sim.toml'
  assert 'place_orders' in snapshot['info']['methods']
  assert [m['id'] for m in snapshot['state']['markets']] == [M, 'b:perp:BTC']
  assert len(snapshot['state']['markets'][0]['bids']) == 5
  assert snapshot['state']['accounts'][0]['equity'] == '100000'
  assert [c['name'] for c in snapshot['checks']['checks']][0] == 'no_self_trades'
  assert snapshot['last_seq'] == len(snapshot['events']) - 1


@pytest.mark.asyncio
async def test_without_sim_there_is_no_flag_and_no_routes(tmp_path: Path):
  """A manager without the sim router has no `health.sim`, and `/api/sim` is a 404."""
  _, _, manager = build(tmp_path)
  async with manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      assert 'sim' not in (await client.get('/api/health')).json()
      assert (await client.get('/api/sim')).status_code == 404
      assert (
        await client.put('/api/sim/crowd', json={'paused': True})
      ).status_code in (
        404,
        405,
      )


@pytest.mark.asyncio
async def test_prices(api: Fixture):
  """Set and move a mid, set the volatility; unknown assets 404, invalid bodies 422."""
  sim, _, client = api
  resp = await client.post('/api/sim/assets/BTC/mid?actor=ui', json={'mid': '61000'})
  assert resp.status_code == 200 and resp.json()['mid'] == '61000'
  resp = await client.post('/api/sim/assets/BTC/mid', json={'move': '-0.01'})
  assert resp.json()['mid'] == '60390'
  assert sim.mid(M) == Decimal('60390')
  assert (
    await client.post('/api/sim/assets/ETH/mid', json={'mid': '1'})
  ).status_code == 404
  for body in ({'mid': '-1'}, {'move': '-1'}, {'mid': '1', 'move': '0.1'}):
    assert (await client.post('/api/sim/assets/BTC/mid', json=body)).status_code == 422
  resp = await client.put(
    '/api/sim/assets/BTC/volatility', json={'volatility': '0.002'}
  )
  assert resp.json()['volatility'] == '0.002'
  resp = await client.put('/api/sim/assets/ETH/volatility', json={'volatility': '0'})
  assert resp.status_code == 404


@pytest.mark.asyncio
async def test_a_shock_that_fills_under_trades_lag(api: Fixture):
  """A move that fills a resting order schedules the lagged delivery on the venue's loop, not a worker thread."""
  sim, _, client = api
  market = await sim.market(M)
  bid = sim.engine.book(M).bids[0].price
  order = await market.place_order({
    'type': 'POST_ONLY',
    'qty': Decimal('0.01'),
    'price': bid,
  })
  await client.post(
    '/api/sim/faults', json={'fault': {'kind': 'trades_lag', 'seconds': 0.1}}
  )
  async with market.trades_stream() as trades:
    resp = await client.post('/api/sim/assets/BTC/mid', json={'move': '-0.01'})
    assert resp.status_code == 200
    trade = await asyncio.wait_for(anext(aiter(trades)), 1)
  assert trade.order_id == order.id


@pytest.mark.asyncio
async def test_books_and_crowd(api: Fixture):
  """Patch a market's crowd (with an encoded id too), pause and regenerate; bad fields 422."""
  sim, _, client = api
  resp = await client.patch(f'/api/sim/markets/{M}', json={'half_spread': '0.001'})
  assert resp.status_code == 200 and resp.json()['book']['half_spread'] == '0.001'
  resp = await client.patch('/api/sim/markets/a%3Aperp%3ABTC', json={'levels': 3})
  assert len(resp.json()['bids']) == 3
  assert (
    await client.patch('/api/sim/markets/zz', json={'levels': 3})
  ).status_code == 404
  resp = await client.patch(f'/api/sim/markets/{M}', json={'tick_size': '1'})
  assert resp.status_code == 422
  resp = await client.put('/api/sim/crowd?actor=ui', json={'paused': True})
  assert resp.json() == {'paused': True} and sim.paused
  assert (await client.post('/api/sim/crowd/regenerate')).status_code == 204
  assert (await client.put('/api/sim/crowd', json={})).status_code == 422


@pytest.mark.asyncio
async def test_faults(api: Fixture):
  """Add with a label, list, remove one (unknown ids too) and clear; invalid faults 422."""
  sim, _, client = api
  body = {'fault': {'kind': 'outage', 'account': 'a'}, 'label': 'preset:outage:a'}
  resp = await client.post('/api/sim/faults?actor=ui', json=body)
  assert resp.status_code == 201
  added = resp.json()
  assert (added['label'], added['fault']['account'], added['live']) == (
    'preset:outage:a',
    'a',
    True,
  )
  assert [f['id'] for f in (await client.get('/api/sim/faults')).json()] == [
    added['id']
  ]
  for bad in ({'kind': 'boom'}, {'kind': 'outage', 'account': 'zz'}):
    assert (
      await client.post('/api/sim/faults', json={'fault': bad})
    ).status_code == 422
  assert (await client.delete(f'/api/sim/faults/{added["id"]}')).status_code == 204
  assert (await client.delete('/api/sim/faults/999')).status_code == 204
  await client.post('/api/sim/faults', json={'fault': {'kind': 'reject'}})
  assert (await client.delete('/api/sim/faults')).status_code == 204
  assert sim.faults.rules == {}


@pytest.mark.asyncio
async def test_checks_and_events(api: Fixture):
  """Read and reset the checks (with a new config, or a refused one); page and filter the events."""
  _, _, client = api
  checks = (await client.get('/api/sim/checks')).json()
  assert {c['status'] for c in checks['checks']} == {'pass', 'off'}
  resp = await client.post('/api/sim/checks/reset?actor=ui')
  assert resp.status_code == 200 and resp.json()['since'] > 0
  body = {'limits': {M: ['1', '1']}, 'settle_within': 6}
  data = (await client.post('/api/sim/checks/reset', json=body)).json()
  assert data['config']['limits'] == {M: ['1', '1']}
  assert data['config']['settle_within'] == 6
  bad = {'limits': {'zz:perp:BTC': ['1', '1']}}
  assert (await client.post('/api/sim/checks/reset', json=bad)).status_code == 422
  await client.patch(f'/api/sim/markets/{M}?actor=ui', json={'levels': 4})
  controls = (await client.get('/api/sim/events', params={'type': 'control'})).json()
  assert [e['action'] for e in controls] == ['checks_reset', 'checks_reset', 'book']
  assert controls[-1]['actor'] == 'ui' and controls[-1]['type'] == 'control'
  ofmarket = (await client.get('/api/sim/events', params={'market': M})).json()
  assert [e['action'] for e in ofmarket] == ['book']
  page = (await client.get('/api/sim/events', params={'after': -1, 'limit': 1})).json()
  assert [e['seq'] for e in page] == [0]
  last = controls[-1]['seq']
  older = (
    await client.get('/api/sim/events', params={'before': last, 'limit': 1})
  ).json()
  assert [e['seq'] for e in older] == [last - 1]
  assert (await client.get('/api/sim/events', params={'limit': 0})).status_code == 400


@pytest.mark.asyncio
async def test_kill_leaves_orders_resting(api: Fixture):
  """A kill without restart stops the quoter without `shutdown()`: its quotes still rest; the kill is logged."""
  sim, manager, client = api
  await manager.start('quoter', 'q1', {'market': M})
  await until(lambda: len(sim.resting(M)) == 2)
  resp = await client.post(
    '/api/sim/tasks/quoter/q1/kill?actor=ui', json={'restart': False}
  )
  assert resp.status_code == 204
  task = manager.runtime.tasks[next(k for k in manager.runtime.tasks if k.id == 'q1')]
  assert task.status == 'stopped'
  assert len(sim.resting(M)) == 2
  killed = [e for e in sim.events if isinstance(e, Killed)]
  assert [(k.task, k.restart, k.actor) for k in killed] == [('quoter/q1', False, 'ui')]
  assert (await client.post('/api/sim/tasks/quoter/q1/kill')).status_code == 409
  assert (await client.post('/api/sim/tasks/nope/q1/kill')).status_code == 404


def test_websocket_sends_snapshot_state_and_events(tmp_path: Path):
  """The feed starts with a snapshot, then sends the state and new events."""
  from starlette.testclient import TestClient

  sim, panel, manager = build(tmp_path)
  with TestClient(manager_api(manager, sim=sim_router(panel))) as client:
    portal = client.portal
    assert portal is not None
    with portal.wrap_async_context_manager(entered(sim, panel, manager)):
      with client.websocket_connect('/api/sim/ws') as ws:
        snapshot = ws.receive_json()
        client.put('/api/sim/crowd?actor=ws', json={'paused': True})
        seen: dict[str, Any] = {}
        while not {'sim_state', 'sim_events', 'sim_checks'} <= set(seen):
          message = ws.receive_json()
          seen.setdefault(message['t'], message)

  assert snapshot['t'] == 'sim_snapshot'
  assert seen['sim_state']['state']['crowd'] in ({'paused': False}, {'paused': True})
  events = seen['sim_events']['events']
  assert (events[0]['type'], events[0]['action'], events[0]['actor']) == (
    'control',
    'pause',
    'ws',
  )
  assert seen['sim_events']['skipped'] == 0
  assert seen['sim_checks']['checks']['since'] == 0
