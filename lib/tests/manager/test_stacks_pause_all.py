"""`pause --all` and `resume --all` through the API: order, scope, and a changed batch."""

from dataclasses import replace
from typing_extensions import Any

import pytest
from httpx import AsyncClient

import test_stacks
from test_stacks import Fixture, Hedger, apply, status
from test_stacks_paused import pause

api = test_stacks.api
"""The manager and HTTP client fixture."""

FEEDS = {'tasks': [{'process': 'st-feed', 'id': 'btc'}]}
"""Infra: the feed the hedger requires."""
HEDGER = {'tasks': [{'process': 'st-hedger', 'id': 'btc', 'params': {'market': 'btc'}}]}


async def every(
  client: AsyncClient, action: str
) -> tuple[dict[str, Any], dict[str, Any]]:
  """Plan `pause-all` or `resume-all`, then confirm it: the plan and the result."""
  planned = await client.post(f'/api/stacks/{action}-all', params={'actor': 'ops'})
  assert planned.status_code == 200, planned.text
  plan = planned.json()
  done = await client.post(
    f'/api/stacks/{action}-all', params={'actor': 'ops', 'confirm': plan['token']}
  )
  assert done.status_code == 200, done.text
  return plan, done.json()


@pytest.mark.asyncio
async def test_pause_all_pauses_dependents_first_and_resume_all_undoes_it(api: Fixture):
  manager, client = api
  # `afeeds` sorts first, so only the dependency puts `btc` before it.
  await apply(client, 'afeeds', FEEDS)
  await apply(client, 'btc', HEDGER)

  plan, done = await every(client, 'pause')

  assert [p['stack'] for p in plan['plans']] == ['btc', 'afeeds']
  results = [(stack, r['ok']) for stack, r in done['results'].items()]
  assert results == [('btc', True), ('afeeds', True)]
  states = manager.stacks.states
  assert states['btc'].status == states['afeeds'].status == 'paused'
  assert status(manager, Hedger, 'btc') == 'stopped'
  [last] = await manager.stacks.audit('btc', limit=1)
  assert last.note == 'pause --all 0'

  plan, done = await every(client, 'resume')

  assert [p['stack'] for p in plan['plans']] == ['afeeds', 'btc']
  assert states['btc'].status == states['afeeds'].status == 'applied'
  assert status(manager, Hedger, 'btc') == 'running'


@pytest.mark.asyncio
async def test_resume_all_leaves_a_stack_paused_by_hand(api: Fixture):
  manager, client = api
  await apply(client, 'afeeds', FEEDS)
  await apply(client, 'btc', HEDGER)
  await pause(client, 'btc')

  plan, _ = await every(client, 'pause')
  assert [p['stack'] for p in plan['plans']] == ['afeeds']

  plan, _ = await every(client, 'resume')
  assert [p['stack'] for p in plan['plans']] == ['afeeds']
  assert manager.stacks.states['btc'].status == 'paused'


@pytest.mark.asyncio
async def test_a_batch_that_changed_is_refused_with_the_new_one(api: Fixture):
  _, client = api
  await apply(client, 'btc', HEDGER)
  planned = (await client.post('/api/stacks/pause-all')).json()
  await apply(client, 'afeeds', FEEDS)

  refused = await client.post(
    '/api/stacks/pause-all', params={'confirm': planned['token']}
  )

  assert refused.status_code == 409
  batch = refused.json()['detail']['batch']
  assert [p['stack'] for p in batch['plans']] == ['btc', 'afeeds']


@pytest.mark.asyncio
async def test_a_task_changing_state_meanwhile_does_not_refuse_the_stop(api: Fixture):
  manager, client = api
  await apply(client, 'afeeds', FEEDS)
  await apply(client, 'btc', HEDGER)
  stacks = manager.stacks
  stacks.states['afeeds'] = replace(stacks.states['afeeds'], status='failed')
  planned = (await client.post('/api/stacks/pause-all')).json()
  await manager.runtime.stop(Hedger, 'btc', actor='runtime')

  done = await client.post(
    '/api/stacks/pause-all', params={'confirm': planned['token']}
  )

  assert done.status_code == 200, done.text
  assert stacks.states['btc'].status == stacks.states['afeeds'].status == 'paused'
  plan = (await client.post('/api/stacks/resume-all')).json()
  assert [p['stack'] for p in plan['plans']] == ['btc']  # a failed stack isn't resumed
