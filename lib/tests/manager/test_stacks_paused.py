"""Pausing stacks through the API: every task stops, resume, takeovers, drift and old pauses."""

from dataclasses import replace
from datetime import datetime, timezone
from typing_extensions import Any

import pytest
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.stacks.model import AuditEntry

import test_stacks
from test_stacks import (
  STACK,
  Feed,
  Fixture,
  Hedger,
  Maker,
  apply,
  make_manager,
  status,
  steps,
  until,
)

api = test_stacks.api
"""The manager and HTTP client fixture."""

PAIR = {
  'tasks': [
    {'process': 'st-maker', 'id': 'btc', 'params': {'market': 'btc'}},
    {'process': 'st-hedger', 'id': 'btc', 'params': {'market': 'btc'}},
  ]
}
"""A pair: the hedger (its feed auto-started, unmanaged) and the maker that requires it."""


async def pause(
  client: AsyncClient, name: str, *, actor: str = 'ops'
) -> tuple[dict[str, Any], dict[str, Any]]:
  """Plan a pause, then confirm it: the plan and the confirmed response."""
  planned = await client.post(f'/api/stacks/{name}/pause', params={'actor': actor})
  assert planned.status_code == 200, planned.text
  plan = planned.json()['plan']
  confirmed = await client.post(
    f'/api/stacks/{name}/pause', params={'actor': actor, 'confirm': plan['token']}
  )
  assert confirmed.status_code == 200, confirmed.text
  return plan, confirmed.json()


@pytest.mark.asyncio
async def test_pause_stops_every_task_and_resume_restarts_them(api: Fixture):
  manager, client = api
  await apply(client, 'btc', PAIR)

  planned = (await client.post('/api/stacks/btc/pause')).json()['plan']
  assert planned['pause'] is True
  assert steps(planned) == [('stop', 'st-maker/btc', -1), ('stop', 'st-hedger/btc', -1)]
  assert (planned['errors'], planned['warnings']) == ([], [])
  assert status(manager, Maker, 'btc') == 'running'
  assert manager.stacks.get('btc').status == 'applied'

  _, paused = await pause(client, 'btc')

  assert paused['result']['ok'] is True
  assert (paused['stack']['status'], paused['stack']['reason']) == (
    'paused',
    'paused by ops',
  )
  assert status(manager, Maker, 'btc') == 'stopped'
  assert status(manager, Hedger, 'btc') == 'stopped'
  await manager.stacks.reconciler.reconcile()
  assert manager.stacks.states['btc'].drift == ()
  assert manager.stacks.states['btc'].status == 'paused'

  resume = (await client.post('/api/stacks/btc/resume')).json()['plan']
  assert [s for s in steps(resume) if s[0] != 'unchanged'] == [
    ('create', 'st-hedger/btc', 0),
    ('create', 'st-maker/btc', 1),
  ]
  resumed = await client.post(
    '/api/stacks/btc/resume', params={'confirm': resume['token']}
  )
  assert resumed.json()['stack']['status'] == 'applied'
  assert status(manager, Hedger, 'btc') == 'running'
  assert status(manager, Maker, 'btc') == 'running'
  audit = (await client.get('/api/stacks/btc/audit')).json()
  assert [e['action'] for e in audit] == ['resume', 'pause', 'apply']
  assert audit[1]['plan']['pause'] is True


@pytest.mark.asyncio
async def test_pause_stops_every_layer_dependents_first(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)

  plan, paused = await pause(client, 'btc')

  assert steps(plan) == [
    ('stop', 'st-maker/btc', -1),
    ('stop', 'st-hedger/btc', -1),
    ('stop', 'st-feed/btc', -1),
  ]
  assert [s['outcome'] for s in paused['result']['steps']] == ['done'] * 3
  assert status(manager, Feed, 'btc') == 'stopped'
  assert manager.stacks.get('btc').status == 'paused'


@pytest.mark.asyncio
async def test_a_one_layer_stack_pauses_by_stopping_its_tasks(api: Fixture):
  manager, client = api
  await apply(client, 'eth', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})

  plan, paused = await pause(client, 'eth')

  assert steps(plan) == [('stop', 'st-feed/eth', -1)]
  assert paused['stack']['status'] == 'paused'
  assert status(manager, Feed, 'eth') == 'stopped'

  again = (await client.post('/api/stacks/eth/pause')).json()['plan']
  assert again['steps'] == []


@pytest.mark.asyncio
async def test_a_stale_or_busy_pause_is_rejected_with_the_new_plan(api: Fixture):
  manager, client = api
  await apply(client, 'btc', PAIR)
  token = (await client.post('/api/stacks/btc/pause')).json()['plan']['token']
  state = manager.stacks.states['btc']
  manager.stacks.states['btc'] = replace(state, status='applying')

  busy = (await client.post('/api/stacks/btc/pause')).json()['plan']
  assert 'engine.busy' in [f['id'] for f in busy['warnings']]
  assert busy['errors'] == []
  manager.stacks.states['btc'] = state
  await manager.stop('st-maker', 'btc')

  rejected = await client.post('/api/stacks/btc/pause', params={'confirm': token})
  assert rejected.status_code == 409
  assert steps(rejected.json()['detail']['plan']) == [('stop', 'st-hedger/btc', -1)]


@pytest.mark.asyncio
async def test_any_start_while_paused_detaches_with_a_warning(api: Fixture, caplog):
  manager, client = api
  await apply(client, 'btc', PAIR)
  await pause(client, 'btc')
  caplog.clear()

  await client.post(
    '/api/task/st-hedger/btc',
    json={'params': {'market': 'btc'}},
    params={'actor': 'marcel'},
  )

  await until(lambda: manager.stacks.states['btc'].status == 'detached')
  reason = 'st-hedger/btc started by marcel while paused'
  assert manager.stacks.states['btc'].reason == reason
  [record] = [r for r in caplog.records if 'detached' in r.getMessage()]
  assert record.levelname == 'WARNING'
  assert record.getMessage() == (
    f'stack btc detached: start st-hedger/btc by marcel (cause: none): {reason}'
  )


@pytest.mark.asyncio
async def test_a_paused_stack_drifts_by_a_running_task_and_a_stop_keeps_it_paused(
  api: Fixture,
):
  manager, client = api
  await apply(client, 'eth', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})
  state = manager.stacks.states['eth']
  manager.stacks.states['eth'] = replace(state, status='paused')

  await manager.stacks.reconciler.reconcile()

  state = manager.stacks.states['eth']
  assert state.status == 'paused'
  assert [(d.key, d.kind) for d in state.drift] == [('st-feed/eth', 'running')]

  await manager.stop('st-feed', 'eth', actor='marcel')
  await manager.stacks.reconciler.reconcile()
  state = manager.stacks.states['eth']
  assert (state.status, state.drift) == ('paused', ())


@pytest.mark.asyncio
async def test_a_pause_from_an_older_engine_loads_as_detached(tmp_path):
  path = tmp_path / 'engine.db'
  async with make_manager(path) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      await apply(client, 'btc', PAIR)
      await apply(client, 'eth', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})
      await pause(client, 'eth')
    state = manager.stacks.states['btc']
    old = replace(state, status='paused', reason='paused by ops')
    await manager.stacks.db.save(old, now=datetime.now(timezone.utc))
    entry = AuditEntry(
      stack='btc', ts=datetime.now(timezone.utc), actor='ops', action='pause'
    )
    await manager.stacks.db.record(entry)

  async with make_manager(path) as manager:
    assert manager.stacks.get('btc').status == 'detached'
    assert manager.stacks.get('btc').reason == 'paused by ops'
    assert manager.stacks.get('eth').status == 'paused'


@pytest.mark.asyncio
async def test_a_restart_while_paused_detaches(api: Fixture):
  manager, client = api
  await apply(client, 'btc', PAIR)
  await pause(client, 'btc')

  await manager.restart('st-hedger', 'btc', {'market': 'btc'}, actor='marcel')

  await until(lambda: manager.stacks.states['btc'].status == 'detached')
  reason = 'st-hedger/btc restarted by marcel while paused'
  assert manager.stacks.states['btc'].reason == reason


@pytest.mark.asyncio
async def test_an_auto_start_of_a_paused_task_detaches_its_stack(api: Fixture):
  manager, client = api
  await apply(client, 'feeds', {'tasks': [{'process': 'st-feed', 'id': 'btc'}]})
  await pause(client, 'feeds')

  hedger = {
    'tasks': [{'process': 'st-hedger', 'id': 'btc', 'params': {'market': 'btc'}}]
  }
  planned = await test_stacks.plan(client, 'btc', hedger)
  [finding] = planned['warnings']
  assert finding['id'] == 'engine.requires-other-stack'
  assert planned['errors'] == []

  await manager.start('st-hedger', 'btc', {'market': 'btc'}, actor='marcel')

  await until(lambda: manager.stacks.states['feeds'].status == 'detached')
  reason = 'st-feed/btc auto-started by st-hedger/btc while paused'
  assert manager.stacks.states['feeds'].reason == reason


@pytest.mark.asyncio
async def test_a_pause_cascading_into_another_stack_detaches_it(api: Fixture, caplog):
  manager, client = api
  await apply(client, 'feeds', {'tasks': [{'process': 'st-feed', 'id': 'btc'}]})
  hedger = {
    'tasks': [{'process': 'st-hedger', 'id': 'btc', 'params': {'market': 'btc'}}]
  }
  await apply(client, 'btc', hedger)
  caplog.clear()

  plan, paused = await pause(client, 'feeds')

  assert plan['errors'] == []
  [finding] = plan['warnings']
  assert finding['id'] == 'engine.stop-cascades'
  assert finding['data']['stops'] == ['st-hedger/btc']
  assert paused['stack']['status'] == 'paused'
  assert status(manager, Hedger, 'btc') == 'stopped'
  reason = 'st-hedger/btc stopped by stack:feeds by ops (requires st-feed/btc)'
  assert manager.stacks.states['btc'].status == 'detached'
  assert manager.stacks.states['btc'].reason == reason
  [record] = [r for r in caplog.records if 'detached' in r.getMessage()]
  assert record.levelname == 'WARNING'
  assert '(cause: st-feed/btc)' in record.getMessage()


@pytest.mark.asyncio
async def test_a_pause_lets_unmanaged_requirements_auto_stop(api: Fixture):
  manager, client = api
  await apply(client, 'btc', PAIR)
  assert status(manager, Feed, 'btc') == 'running'

  await pause(client, 'btc')

  await until(lambda: status(manager, Feed, 'btc') == 'stopped')
  assert manager.stacks.states['btc'].status == 'paused'
