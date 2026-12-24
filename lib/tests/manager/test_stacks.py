"""Stacks: planning order, tokens, errors and warnings, apply, reconcile, adoption and persistence."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing_extensions import Any, cast
import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.config import DaemonConfig, EngineConfig
from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.stack_runtime import actor_stack, now, stack_actor
from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  State,
)
from tribulnation.engine.runtime import ControlAction, Runtime
from tribulnation.engine.stacks.model import StackSpec


class FeedParams(BaseParams):
  """Auto-startable: every field has a default."""

  depth: int = 10


class Feed(Process[FeedParams], name='st-feed'):
  """A market feed; ready once running."""

  ready = State[bool](False)
  halted = State[bool](False)
  """Never set: what `Stuck` waits for."""

  async def run(self):
    self.ready.set(True)
    await asyncio.Event().wait()


class HedgerParams(BaseParams):
  """A hedger needs a market."""

  market: str
  size: int = 1


class Hedger(Process[HedgerParams], name='st-hedger'):
  """Requires the feed of its market; publishes its position."""

  position = State[int](0)

  @Handle.require(Feed, when=Feed.ready)
  def feed(self) -> str:
    return self.params.market

  async def run(self):
    self.position.set(self.params.size)
    await asyncio.Event().wait()


class MakerParams(BaseParams):
  """A maker quotes one market."""

  market: str


class Maker(Process[MakerParams], name='st-maker'):
  """Requires the hedger of its market, which can't be auto-started."""

  @Handle.require(Hedger)
  def hedger(self) -> str:
    return self.params.market

  async def run(self):
    await asyncio.Event().wait()


class Stuck(Process[FeedParams], name='st-stuck'):
  """Waits for a feed State that never holds, so it never runs."""

  @Handle.require(Feed, when=Feed.halted)
  def feed(self) -> str:
    return 'btc'

  async def run(self):
    await asyncio.Event().wait()


class Gate(Process[FeedParams], name='st-gate'):
  """Ready once `opened` is set: holds a re-apply in its next layer."""

  opened: asyncio.Event | None = None
  ready = State[bool](False)

  async def run(self):
    assert Gate.opened is not None
    await Gate.opened.wait()
    self.ready.set(True)
    await asyncio.Event().wait()


class Gated(Process[FeedParams], name='st-gated'):
  """Requires the gate, ready."""

  @Handle.require(Gate, when=Gate.ready)
  def gate(self) -> str:
    return 'btc'

  async def run(self):
    await asyncio.Event().wait()


class Done(Process[FeedParams], name='st-done'):
  """Stops itself once `finish` is set, as a strategy does when it's done."""

  finish: asyncio.Event | None = None

  async def run(self):
    assert Done.finish is not None
    await Done.finish.wait()
    await self.tasks.stop(Done, self.id)


Fixture = tuple[Manager, AsyncClient]

STACK = {
  'owner': 'desk',
  'labels': {'coin': 'btc'},
  'tasks': [
    {'process': 'st-maker', 'id': 'btc', 'params': {'market': 'btc'}},
    {'process': 'st-hedger', 'id': 'btc', 'params': {'market': 'btc'}},
    {'process': 'st-feed', 'id': 'btc'},
  ],
}


def make_manager(path: Path, **stacks: Any) -> Manager:
  """A manager over a fast runtime with the test processes registered."""
  runtime = Runtime(cast(Any, None), waiting_timeout=2.0, auto_stop_grace=0.05)
  config = EngineConfig(
    daemon=DaemonConfig(
      stacks=DaemonConfig.StacksConfig(**{'ready_timeout': 0.5, **stacks})
    )
  )
  manager = Manager(runtime, Store(path), config)
  return manager.register(Feed, Hedger, Maker, Stuck, Done)


@pytest_asyncio.fixture
async def api(tmp_path) -> AsyncIterator[Fixture]:
  """A manager with the stack processes, and an HTTP client on its API."""
  async with make_manager(tmp_path / 'engine.db') as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      yield manager, client


async def until(condition: Callable[[], bool], timeout: float = 3):
  """Wait until a condition holds."""
  async with asyncio.timeout(timeout):
    while not condition():
      await asyncio.sleep(0.005)


def status(manager: Manager, process: type[Process[Any]], id: str) -> str | None:
  """A task's status, if it exists."""
  info = manager.runtime.get(process, id)
  return None if info is None else info.status


async def plan(client: AsyncClient, name: str, body: dict[str, Any]) -> dict[str, Any]:
  """`PUT` without confirm: the plan."""
  response = await client.put(f'/api/stacks/{name}', json=body)
  assert response.status_code == 200, response.text
  return response.json()['plan']


async def apply(
  client: AsyncClient, name: str, body: dict[str, Any], *, actor: str = 'tester'
) -> dict[str, Any]:
  """Plan, then apply with the plan's token."""
  token = (await plan(client, name, body))['token']
  response = await client.put(
    f'/api/stacks/{name}', json=body, params={'confirm': token, 'actor': actor}
  )
  assert response.status_code == 200, response.text
  return response.json()


def steps(plan: dict[str, Any]) -> list[tuple[str, str, int]]:
  """A plan's steps as `(action, key, layer)`."""
  return [(s['action'], s['key'], s['layer']) for s in plan['steps']]


# Planning


@pytest.mark.asyncio
async def test_plan_orders_creates_by_dependency_and_changes_nothing(api: Fixture):
  manager, client = api

  planned = await plan(client, 'btc', STACK)

  assert steps(planned) == [
    ('create', 'st-feed/btc', 0),
    ('create', 'st-hedger/btc', 1),
    ('create', 'st-maker/btc', 2),
  ]
  assert (planned['errors'], planned['warnings']) == ([], [])
  assert planned['steps'][0]['params'] == {'depth': 10}  # normalized
  assert manager.runtime.list() == []
  assert (await client.get('/api/stacks')).json() == []


@pytest.mark.asyncio
async def test_apply_starts_layers_in_order_attributed_to_the_stack(api: Fixture):
  manager, client = api
  actions: list[ControlAction] = []
  manager.runtime.events.control_handlers.append(actions.append)

  body = await apply(client, 'btc', STACK)

  assert body['result']['ok'] is True
  assert [s['outcome'] for s in body['result']['steps']] == ['done'] * 3
  assert [(a.action, a.key, a.actor) for a in actions] == [
    ('start', 'st-feed/btc', 'stack:btc by tester'),
    ('start', 'st-hedger/btc', 'stack:btc by tester'),
    ('start', 'st-maker/btc', 'stack:btc by tester'),
  ]
  stack = body['stack']
  assert (stack['status'], stack['applied_by']) == ('applied', 'tester')
  assert {f'{t["process"]}/{t["id"]}' for t in stack['live']} == {
    'st-feed/btc',
    'st-hedger/btc',
    'st-maker/btc',
  }
  assert all(t['status'] == 'running' for t in stack['live'])
  audit = (await client.get('/api/stacks/btc/audit')).json()
  assert [(e['action'], e['actor'], e['result']['ok']) for e in audit] == [
    ('apply', 'tester', True)
  ]


@pytest.mark.asyncio
async def test_restart_shows_param_diff_and_disrupted_dependents(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)
  changed = {**STACK, 'tasks': [*STACK['tasks']]}
  changed['tasks'][1] = {
    'process': 'st-hedger',
    'id': 'btc',
    'params': {'market': 'btc', 'size': 3},
  }

  planned = await plan(client, 'btc', changed)

  assert steps(planned) == [
    ('unchanged', 'st-feed/btc', 0),
    ('restart', 'st-hedger/btc', 1),
    ('unchanged', 'st-maker/btc', 2),
  ]
  restart = planned['steps'][1]
  assert restart['diff'] == {'size': {'before': 1, 'after': 3}}
  assert restart['disrupts'] == ['st-maker/btc']
  assert planned['steps'][0]['adopt'] is False

  body = await apply(client, 'btc', changed)
  assert body['result']['ok'] is True
  info = manager.runtime.get(Hedger, 'btc')
  assert info is not None and info.params.size == 3
  await until(lambda: manager.stacks.states['btc'].status == 'applied')


@pytest.mark.asyncio
async def test_dropped_tasks_stop_dependents_first(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)
  actions: list[ControlAction] = []
  manager.runtime.events.control_handlers.append(actions.append)

  planned = await plan(client, 'btc', {'tasks': []})

  assert steps(planned) == [
    ('stop', 'st-maker/btc', -1),
    ('stop', 'st-hedger/btc', -1),
    ('stop', 'st-feed/btc', -1),
  ]
  body = await apply(client, 'btc', {'tasks': []})
  assert body['result']['ok'] is True
  assert [a.key for a in actions if a.action == 'stop'] == [
    'st-maker/btc',
    'st-hedger/btc',
    'st-feed/btc',
  ]
  assert manager.stacks.states['btc'].status == 'applied'


@pytest.mark.asyncio
async def test_stale_token_is_a_409_with_the_new_plan(api: Fixture):
  manager, client = api
  token = (await plan(client, 'btc', STACK))['token']
  await manager.start('st-feed', 'btc', {'depth': 5})

  response = await client.put('/api/stacks/btc', json=STACK, params={'confirm': token})

  assert response.status_code == 409
  detail = response.json()['detail']
  assert detail['reason'] == 'changed'
  assert detail['plan']['token'] != token
  assert steps(detail['plan'])[0] == ('restart', 'st-feed/btc', 0)
  assert status(manager, Hedger, 'btc') is None


@pytest.mark.asyncio
async def test_same_state_gives_the_same_token(api: Fixture):
  _, client = api
  first = await plan(client, 'btc', STACK)
  second = await plan(client, 'btc', STACK)
  assert first['token'] == second['token']


@pytest.mark.asyncio
async def test_the_token_changes_when_the_errors_do(api: Fixture):
  manager, client = api
  body = {'tasks': [{'process': 'st-maker', 'id': 'btc', 'params': {'market': 'btc'}}]}
  blocked = await plan(client, 'm', body)
  assert [e['id'] for e in blocked['errors']] == ['engine.unmet-dependency']

  await manager.start('st-hedger', 'btc', {'market': 'btc'})
  await until(lambda: status(manager, Hedger, 'btc') == 'running')
  unblocked = await plan(client, 'm', body)

  assert unblocked['errors'] == []
  assert steps(unblocked) == steps(blocked)
  assert unblocked['token'] != blocked['token']
  response = await client.put(
    '/api/stacks/m', json=body, params={'confirm': blocked['token']}
  )
  assert response.status_code == 409
  assert response.json()['detail']['reason'] == 'changed'


# Errors and warnings


@pytest.mark.asyncio
async def test_errors_block_the_plan(api: Fixture):
  manager, client = api
  body = {
    'tasks': [
      {'process': 'st-maker', 'id': 'eth', 'params': {'market': 'eth'}},
      {'process': 'st-hedger', 'id': 'sol', 'params': {}},
      {'process': 'nope', 'id': 'x'},
      {'process': 'st-feed', 'id': 'btc', 'params': {'depth': 'deep'}},
    ]
  }

  planned = await plan(client, 'bad', body)

  ids = {f['id'] for f in planned['errors']}
  assert ids == {
    'engine.unmet-dependency',
    'engine.invalid-params',
    'engine.unknown-process',
  }
  response = await client.put(
    '/api/stacks/bad', json=body, params={'confirm': planned['token']}
  )
  assert response.status_code == 409
  assert response.json()['detail']['reason'] == 'blocked'
  assert manager.runtime.list() == []


@pytest.mark.asyncio
async def test_an_unknown_param_blocks_the_plan(api: Fixture):
  _, client = api
  body = {'tasks': [{'process': 'st-feed', 'id': 'btc', 'params': {'dpeth': 5}}]}

  planned = await plan(client, 'typo', body)

  (finding,) = planned['errors']
  assert finding['id'] == 'engine.invalid-params'
  (error,) = finding['data']['errors']
  assert (error['type'], error['loc']) == ('extra_forbidden', ['dpeth'])


@pytest.mark.asyncio
async def test_auto_started_dependency_is_reported_and_stays_unmanaged(api: Fixture):
  manager, client = api
  body = {'tasks': [{'process': 'st-hedger', 'id': 'btc', 'params': {'market': 'btc'}}]}

  planned = await plan(client, 'h', body)

  assert planned['errors'] == []
  assert [f['id'] for f in planned['warnings']] == ['engine.auto-start']
  await apply(client, 'h', body)
  assert status(manager, Feed, 'btc') == 'running'
  assert manager.stacks.members() == {'st-hedger/btc': 'h'}


@pytest.mark.asyncio
async def test_a_task_belongs_to_one_stack(api: Fixture):
  _, client = api
  await apply(client, 'btc', STACK)

  planned = await plan(
    client, 'other', {'tasks': [{'process': 'st-feed', 'id': 'btc'}]}
  )

  assert [(f['id'], f['data']['stack']) for f in planned['errors']] == [
    ('engine.other-stack', 'btc')
  ]


# Apply failures


@pytest.mark.asyncio
async def test_partial_failure_stops_and_marks_the_stack_failed(api: Fixture):
  manager, client = api
  body = {
    'tasks': [
      {'process': 'st-feed', 'id': 'btc'},
      {'process': 'st-stuck', 'id': 'x'},
      {'process': 'st-hedger', 'id': 'btc', 'params': {'market': 'btc'}},
      {'process': 'st-maker', 'id': 'btc', 'params': {'market': 'btc'}},
    ]
  }

  result = (await apply(client, 'mixed', body))['result']

  outcomes = [(s['key'], s['outcome']) for s in result['steps']]
  assert outcomes[0] == ('st-feed/btc', 'done')
  assert ('st-stuck/x', 'failed') in outcomes
  assert ('st-maker/btc', 'skipped') in outcomes
  assert result['ok'] is False
  assert 'st-stuck/x' in result['reason']
  assert 'not running after 0.5s (still waiting)' in result['reason']
  state = manager.stacks.get('mixed')
  assert state.status == 'failed'
  assert state.reason == result['reason']
  assert status(manager, Maker, 'btc') is None


# Reconcile


@pytest.mark.asyncio
async def test_manual_stop_detaches_and_resume_reapplies(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)

  await client.delete('/api/task/st-hedger/btc', params={'actor': 'marcel'})

  state = manager.stacks.get('btc')
  assert state.status == 'detached'
  assert state.reason == 'st-hedger/btc stopped by marcel'
  assert status(manager, Maker, 'btc') == 'stopped'

  resume = await client.post('/api/stacks/btc/resume')
  planned = resume.json()['plan']
  assert [s for s in steps(planned) if s[0] != 'unchanged'] == [
    ('create', 'st-hedger/btc', 1),
    ('create', 'st-maker/btc', 2),
  ]
  assert manager.stacks.get('btc').status == 'detached'
  resumed = await client.post(
    '/api/stacks/btc/resume', params={'confirm': planned['token'], 'actor': 'marcel'}
  )
  assert resumed.json()['result']['ok'] is True
  assert resumed.json()['stack']['status'] == 'applied'
  assert status(manager, Maker, 'btc') == 'running'
  audit = (await client.get('/api/stacks/btc/audit')).json()
  assert [e['action'] for e in audit] == ['resume', 'detach', 'apply']
  assert audit[1]['note'] == 'st-hedger/btc stopped by marcel'
  assert audit[1]['plan'] is None


@pytest.mark.asyncio
async def test_stack_stops_and_restarts_dont_detach_it(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)
  await apply(client, 'btc', {'tasks': STACK['tasks'][1:]})
  assert manager.stacks.get('btc').status == 'applied'


@pytest.mark.asyncio
async def test_pause_and_delete_stops_name_the_stack_and_its_actor(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)
  actions: list[ControlAction] = []
  manager.runtime.events.control_handlers.append(actions.append)

  token = (await client.post('/api/stacks/btc/pause')).json()['plan']['token']
  await client.post('/api/stacks/btc/pause', params={'confirm': token, 'actor': 'ops'})
  assert manager.stacks.get('btc').status == 'paused'
  assert {(a.action, a.actor) for a in actions} == {('stop', 'stack:btc by ops')}

  actions.clear()
  token = (await client.post('/api/stacks/btc/resume')).json()['plan']['token']
  await client.post('/api/stacks/btc/resume', params={'confirm': token, 'actor': 'ui'})
  assert manager.stacks.get('btc').status == 'applied'
  assert {(a.action, a.actor) for a in actions} == {('start', 'stack:btc by ui')}

  actions.clear()
  token = (await client.delete('/api/stacks/btc')).json()['plan']['token']
  await client.delete('/api/stacks/btc', params={'confirm': token, 'actor': 'cli'})
  assert {(a.action, a.actor) for a in actions} == {('stop', 'stack:btc by cli')}


def test_stack_actor_names_the_stack_and_who_applied_it():
  assert stack_actor('btc', 'ui') == 'stack:btc by ui'
  assert actor_stack('stack:btc by ui') == 'btc'
  assert actor_stack('stack:btc by st-hedger/btc') == 'btc'
  assert actor_stack('stack:btc') == 'btc'  # before 0.13
  assert actor_stack('ui') is None
  assert actor_stack('st-hedger/btc') is None


@pytest.mark.asyncio
async def test_only_another_actor_detaches_a_stack(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)
  await apply(client, 'eth', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})
  reconciler = manager.stacks.reconciler

  def stop(actor: str):
    reconciler.controlled(
      ControlAction(
        ts=now(),
        key='st-feed/btc',
        action='stop',
        actor=actor,
      )
    )

  for actor in ('stack:btc by ui', 'stack:btc', 'runtime'):
    stop(actor)
    assert manager.stacks.states['btc'].status == 'applied', actor

  stop('stack:eth by ui')
  state = manager.stacks.states['btc']
  assert (state.status, state.reason) == (
    'detached',
    'st-feed/btc stopped by stack:eth by ui',
  )


@pytest.mark.asyncio
async def test_a_task_stopping_itself_drifts_its_stack_without_detaching_it(
  api: Fixture,
):
  manager, client = api
  Done.finish = asyncio.Event()
  await apply(client, 'btc', {'tasks': [{'process': 'st-done', 'id': 'btc'}]})

  Done.finish.set()

  await until(lambda: manager.stacks.states['btc'].status == 'drifted')
  assert status(manager, Done, 'btc') == 'stopped'
  audit = (await client.get('/api/stacks/btc/audit')).json()
  assert [e['action'] for e in audit] == ['apply']


@pytest.mark.asyncio
async def test_restart_with_other_params_detaches_but_a_bounce_does_not(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)

  await client.post(
    '/api/task/st-feed/btc/restart',
    json={'params': {'depth': 10}},
    params={'actor': 'ops'},
  )
  await until(lambda: status(manager, Feed, 'btc') == 'running')
  await until(lambda: not manager.stacks.reconciler.touched)
  assert manager.stacks.states['btc'].status == 'applied'

  await client.post(
    '/api/task/st-hedger/btc/restart',
    json={'params': {'market': 'btc', 'size': 9}},
    params={'actor': 'ops'},
  )

  await until(lambda: manager.stacks.states['btc'].status == 'detached')
  state = manager.stacks.states['btc']
  assert state.reason == 'st-hedger/btc restarted with other params by ops'
  assert [(d.key, d.kind) for d in state.drift] == [('st-hedger/btc', 'params')]
  assert state.drift[0].diff['size'].before == 9
  assert state.drift[0].diff['size'].after == 1
  audit = (await client.get('/api/stacks/btc/audit')).json()
  assert (audit[0]['action'], audit[0]['actor']) == ('detach', 'ops')

  await client.post(
    '/api/task/st-hedger/btc/restart', json={'params': {'market': 'btc', 'size': 1}}
  )
  await until(lambda: not manager.stacks.states['btc'].drift)
  assert manager.stacks.states['btc'].status == 'detached'


@pytest.mark.asyncio
async def test_a_small_audit_limit_keeps_the_newest_across_stacks(api: Fixture):
  """A detach carries its action's time but is stored later, after another stack's apply."""
  manager, client = api
  await apply(client, 'btc', STACK)
  await client.post(
    '/api/task/st-hedger/btc/restart', json={'params': {'market': 'btc', 'size': 9}}
  )
  await apply(client, 'eth', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})
  await until(lambda: manager.stacks.states['btc'].status == 'detached')

  audit = (await client.get('/api/audit')).json()
  assert [(e.get('stack'), e['action']) for e in audit] == [
    ('eth', 'apply'),
    ('btc', 'detach'),
    (None, 'restart'),
    ('btc', 'apply'),
  ]
  for limit in range(1, 4):
    assert (await client.get(f'/api/audit?limit={limit}')).json() == audit[:limit]


# Adoption and delete


@pytest.mark.asyncio
async def test_adopting_unmanaged_tasks_is_a_plan_without_actions(api: Fixture):
  manager, client = api
  await manager.start('st-feed', 'eth')
  await until(lambda: status(manager, Feed, 'eth') == 'running')
  actions: list[ControlAction] = []
  manager.runtime.events.control_handlers.append(actions.append)
  body = {'tasks': [{'process': 'st-feed', 'id': 'eth'}]}

  planned = await plan(client, 'eth', body)
  assert steps(planned) == [('unchanged', 'st-feed/eth', 0)]
  assert planned['steps'][0]['adopt'] is True

  applied = await apply(client, 'eth', body)
  assert applied['result'] == {'ok': True, 'steps': [], 'reason': None}
  assert actions == []
  assert manager.stacks.members() == {'st-feed/eth': 'eth'}
  assert applied['stack']['live'][0]['stack'] == 'eth'


@pytest.mark.asyncio
async def test_delete_stops_in_reverse_order_or_releases(api: Fixture):
  manager, client = api
  await apply(client, 'btc', STACK)
  await apply(client, 'eth', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})

  planned = (await client.delete('/api/stacks/btc')).json()['plan']
  assert planned['delete'] is True
  assert steps(planned) == [
    ('stop', 'st-maker/btc', -1),
    ('stop', 'st-hedger/btc', -1),
    ('stop', 'st-feed/btc', -1),
  ]
  deleted = await client.delete('/api/stacks/btc', params={'confirm': planned['token']})
  assert deleted.json()['result']['ok'] is True
  assert 'stack' not in deleted.json()
  assert status(manager, Feed, 'btc') == 'stopped'
  assert (await client.get('/api/stacks/btc')).status_code == 404
  assert (await client.get('/api/stacks/btc/audit')).json()[0]['action'] == 'delete'

  released = (await client.delete('/api/stacks/eth', params={'release': True})).json()
  assert released['plan']['steps'] == []
  await client.delete(
    '/api/stacks/eth', params={'release': True, 'confirm': released['plan']['token']}
  )
  assert status(manager, Feed, 'eth') == 'running'
  assert manager.stacks.members() == {}


@pytest.mark.asyncio
async def test_invalid_name_and_unknown_stack(api: Fixture):
  _, client = api
  assert (await client.put('/api/stacks/bad name', json={})).status_code == 422
  assert (await client.post('/api/stacks/none/pause')).status_code == 404
  assert (await client.post('/api/stacks/none/resume')).status_code == 404


# Persistence


@pytest.mark.asyncio
async def test_stacks_persist_and_show_drift_after_restart(tmp_path):
  path = tmp_path / 'engine.db'
  async with make_manager(path) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      await apply(client, 'btc', STACK)

  async with make_manager(path) as manager:
    state = manager.stacks.get('btc')
    assert [t.key for t in state.spec.tasks] == [
      'st-maker/btc',
      'st-hedger/btc',
      'st-feed/btc',
    ]
    assert state.spec.labels == {'coin': 'btc'}
    assert manager.runtime.list() == []
    await until(lambda: manager.stacks.states['btc'].status == 'drifted')
    kinds = {d.kind for d in manager.stacks.states['btc'].drift}
    assert kinds == {'missing'}
    assert len(await manager.stacks.audit('btc')) == 1


@pytest.mark.asyncio
async def test_reapply_on_start_restores_applied_stacks_but_not_paused(tmp_path):
  path = tmp_path / 'engine.db'
  async with make_manager(path) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      await apply(client, 'btc', STACK)
      await apply(client, 'eth', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})
      token = (await client.post('/api/stacks/eth/pause')).json()['plan']['token']
      await client.post('/api/stacks/eth/pause', params={'confirm': token})

  manager = make_manager(path, reapply_on_start=True)
  actions: list[ControlAction] = []
  manager.runtime.events.control_handlers.append(actions.append)
  async with manager:
    await reapplied(manager)
    assert status(manager, Maker, 'btc') == 'running'
    assert status(manager, Feed, 'eth') is None
    assert {a.actor for a in actions} == {'stack:btc by engine'}
    assert manager.stacks.get('btc').status == 'applied'
    assert manager.stacks.get('eth').status == 'paused'
    audit = await manager.stacks.audit('btc')
    assert (audit[0].action, audit[0].actor) == ('reapply', 'engine')
    assert audit[0].result is not None and audit[0].result.ok
    assert audit[0].note is None


@pytest.mark.asyncio
async def test_reapply_on_start_fails_a_stack_whose_plan_has_errors(tmp_path):
  path = tmp_path / 'engine.db'
  async with make_manager(path) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      await apply(client, 'btc', STACK)

  runtime = Runtime(cast(Any, None), waiting_timeout=2.0, auto_stop_grace=0.05)
  stacks = DaemonConfig.StacksConfig(reapply_on_start=True)
  config = EngineConfig(daemon=DaemonConfig(stacks=stacks))
  manager = Manager(runtime, Store(path), config).register(Feed, Hedger)  # no maker
  async with manager:
    await reapplied(manager)
    state = manager.stacks.get('btc')
    assert state.status == 'failed'
    assert state.reason == (
      "not re-applied on start: st-maker/btc: no process named 'st-maker' is registered"
    )
    assert status(manager, Feed, 'btc') is None
    (entry, *_) = await manager.stacks.audit('btc')
    assert (entry.action, entry.actor, entry.note) == (
      'reapply',
      'engine',
      state.reason,
    )
    assert entry.plan is not None and entry.plan.blocked
    assert [e.id for e in entry.plan.errors] == ['engine.unknown-process']
    assert entry.result is None


async def reapplied(manager: Manager):
  """Wait for the background re-apply on start to end."""
  assert manager.stacks.reapplying is not None
  await asyncio.wait({manager.stacks.reapplying})


GATED = {
  'tasks': [
    {'process': 'st-gated', 'id': 'btc'},
    {'process': 'st-gate', 'id': 'btc'},
  ]
}


async def held_reapply(path: Path) -> Manager:
  """A manager re-applying stack `a` (held at its gate) before `b` (`st-feed/eth`)."""
  Gate.opened = asyncio.Event()
  Gate.opened.set()
  async with make_manager(path).register(Gate, Gated) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      await apply(client, 'a', GATED)
      await apply(client, 'b', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})
  Gate.opened = asyncio.Event()
  manager = make_manager(path, reapply_on_start=True, ready_timeout=30)
  return manager.register(Gate, Gated)


@pytest.mark.asyncio
async def test_api_serves_while_reapply_runs(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager) as client:
      assert (await client.get('/api/health')).json()['reapply'] == 'running'
      open_gate()
      await reapplied(manager)
      assert (await client.get('/api/health')).json()['reapply'] == 'done'
      assert status(manager, Feed, 'eth') == 'running'


@asynccontextmanager
async def served(manager: Manager) -> AsyncIterator[AsyncClient]:
  """A client of `manager`, once its re-apply is held at stack `a`'s gate."""
  transport = ASGITransport(app=manager_api(manager))
  async with AsyncClient(transport=transport, base_url='http://test') as client:
    await until(lambda: status(manager, Gated, 'btc') == 'waiting')
    yield client


def open_gate():
  """Let the gate's task become ready."""
  assert Gate.opened is not None
  Gate.opened.set()


@pytest.mark.asyncio
async def test_a_task_stop_during_reapply_leaves_its_stack_alone(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager) as client:
      # Not started yet: stack `b` comes after `a`.
      response = await client.delete('/api/task/st-feed/eth', params={'actor': 'ops'})
      assert response.status_code == 204
      open_gate()
      await reapplied(manager)
      assert status(manager, Feed, 'eth') is None
      # Left as stored (drifted once reconciled), not re-applied.
      assert manager.stacks.get('b').status in ('applied', 'drifted')
      assert (await manager.stacks.audit('b', limit=1))[0].actor != 'engine'
      assert manager.stacks.get('a').status == 'applied'
      assert (await client.get('/api/health')).json()['reapply'] == 'done'


@pytest.mark.asyncio
async def test_a_task_start_during_reapply_leaves_its_stack_alone(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager) as client:
      response = await client.post(
        '/api/task/st-feed/eth', json={'params': {'depth': 99}}, params={'actor': 'ops'}
      )
      assert response.status_code == 201, response.text
      open_gate()  # at once: no wait for the reconciler to drift `b`
      await reapplied(manager)
      info = manager.runtime.get(Feed, 'eth')
      assert info is not None and info.params.depth == 99
      assert (await manager.stacks.audit('b', limit=1))[0].actor != 'engine'
      assert manager.stacks.reapply_status == 'done'


@pytest.mark.asyncio
async def test_a_rejected_task_start_during_reapply_does_not_skip_its_stack(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager) as client:
      response = await client.post(
        '/api/task/st-feed/eth',
        json={'params': {'depth': 'x'}},
        params={'actor': 'ops'},
      )
      assert response.status_code == 422, response.text
      open_gate()
      await reapplied(manager)
      assert status(manager, Feed, 'eth') == 'running'
      assert (await manager.stacks.audit('b', limit=1))[0].actor == 'engine'
      assert manager.stacks.reapply_status == 'done'


@pytest.mark.asyncio
async def test_a_task_stop_of_the_stack_being_applied_waits_then_detaches_it(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager):
      stopping = asyncio.create_task(manager.stop('st-gated', 'btc', actor='ops'))
      await asyncio.sleep(0)  # settling: queued on the lock, behind the apply of `a`
      assert not stopping.done()
      open_gate()
      await stopping
      await reapplied(manager)
      state = manager.stacks.get('a')
      assert (state.status, state.reason) == ('detached', 'st-gated/btc stopped by ops')
      assert manager.stacks.get('b').status == 'applied'
      assert manager.stacks.reapply_status == 'done'


@pytest.mark.asyncio
async def test_a_stack_a_person_applies_during_reapply_is_not_applied_again(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager):
      spec = manager.stacks.get('b').spec  # applied again as it is
      token = (await manager.stacks.plan(spec))[0].token
      applying = asyncio.create_task(
        manager.stacks.apply(spec, actor='ops', confirm=token)
      )
      await asyncio.sleep(0)  # queued on the lock, behind the apply of `a`
      assert not applying.done()
      open_gate()
      await applying
      await reapplied(manager)
      assert manager.stacks.get('b').status == 'applied'
      assert (await manager.stacks.audit('b', limit=1))[0].actor == 'ops'
      assert manager.stacks.reapply_status == 'done'


@pytest.mark.asyncio
async def test_a_stack_pause_during_reapply_waits_and_the_reapply_goes_on(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager) as client:
      token = (await client.post('/api/stacks/b/pause')).json()['plan']['token']
      pausing = asyncio.create_task(
        manager.stacks.pause('b', actor='ops', confirm=token)
      )
      await asyncio.sleep(0)  # queued on the lock, behind the apply of `a`
      assert not pausing.done()
      open_gate()
      await pausing
      await reapplied(manager)
      assert manager.stacks.reapply_status == 'done'
      assert manager.stacks.get('a').status == 'applied'
      assert manager.stacks.get('b').status == 'paused'
      assert status(manager, Feed, 'eth') is None


@pytest.mark.asyncio
async def test_pause_all_during_reapply_then_resume_all_restores_every_stack(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager) as client:
      token = (await client.post('/api/stacks/pause-all')).json()['token']
      async with asyncio.timeout(1):  # not held by the re-apply's wait
        response = await client.post(
          '/api/stacks/pause-all', params={'confirm': token, 'actor': 'ops'}
        )
      assert response.status_code == 200, response.text
      assert all(r['ok'] for r in response.json()['results'].values())
      assert manager.stacks.reapply_status == 'stopped'
      open_gate()
      await asyncio.sleep(0.1)
      assert manager.active() == []
      assert {s.status for s in manager.stacks.all()} == {'paused'}

      batch = (await client.post('/api/stacks/resume-all')).json()
      assert sorted(p['stack'] for p in batch['plans']) == ['a', 'b']
      response = await client.post(
        '/api/stacks/resume-all', params={'confirm': batch['token'], 'actor': 'ops'}
      )
      assert response.status_code == 200, response.text
      assert {s.status for s in manager.stacks.all()} == {'applied'}
      assert status(manager, Gated, 'btc') == 'running'
      assert status(manager, Feed, 'eth') == 'running'


@pytest.mark.asyncio
async def test_a_stop_rejected_or_a_no_op_does_not_end_reapply(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    async with served(manager) as client:
      response = await client.post('/api/stacks/pause-all', params={'confirm': 'x'})
      assert response.status_code == 409
      response = await client.delete('/api/task/st-feed/none')
      assert response.status_code == 204
      assert manager.stacks.reapply_status == 'running'
      open_gate()
      await reapplied(manager)
      assert {s.status for s in manager.stacks.all()} == {'applied'}


@pytest.mark.asyncio
async def test_a_stack_that_raises_is_failed_and_so_is_the_reapply(
  tmp_path, monkeypatch
):
  path = tmp_path / 'engine.db'
  manager = await held_reapply(path)
  plan = manager.stacks.plan

  async def broken(spec: StackSpec, **kwargs: Any):
    if spec.name == 'a':
      raise RuntimeError('boom')
    return await plan(spec, **kwargs)

  monkeypatch.setattr(manager.stacks, 'plan', broken)
  async with manager:
    await reapplied(manager)
    assert manager.stacks.reapply_status == 'failed'
    state = manager.stacks.get('a')
    assert state.status == 'failed'
    assert state.reason == "re-apply on start raised: RuntimeError('boom')"
    assert manager.stacks.get('b').status == 'applied'


@pytest.mark.asyncio
async def test_shutdown_during_reapply_keeps_the_stack_to_reapply_next_start(tmp_path):
  path = tmp_path / 'engine.db'
  async with await held_reapply(path) as manager:
    await until(lambda: status(manager, Gated, 'btc') == 'waiting')
  async with make_manager(path).register(Gate, Gated) as manager:
    assert manager.stacks.states['a'].status in ('applied', 'drifted')


# Feed


def test_websocket_sends_stacks_and_their_changes(tmp_path):
  from starlette.testclient import TestClient

  manager = make_manager(tmp_path / 'engine.db')
  with TestClient(manager_api(manager)) as client:
    portal = client.portal
    assert portal is not None
    portal.call(manager.__aenter__)
    try:
      with client.websocket_connect('/api/ws') as ws:
        assert ws.receive_json()['t'] == 'snapshot'
        assert ws.receive_json() == {'t': 'stacks', 'data': []}
        body = {'tasks': [{'process': 'st-feed', 'id': 'eth'}]}
        token = client.put('/api/stacks/eth', json=body).json()['plan']['token']
        client.put('/api/stacks/eth', json=body, params={'confirm': token})
        statuses = []
        while 'applied' not in statuses:
          event = ws.receive_json()
          if event['t'] == 'stack':
            statuses.append(event['data']['status'])
    finally:
      portal.call(manager.__aexit__, None, None, None)

  assert statuses[0] == 'applying'
  assert statuses[-1] == 'applied'


@pytest.mark.asyncio
async def test_a_v2_database_gains_the_stack_tables(tmp_path):
  import sqlite3

  path = tmp_path / 'engine.db'
  async with Store(path):
    pass
  with sqlite3.connect(path) as db:
    db.execute('DROP TABLE stacks')
    db.execute('DROP TABLE stack_audit')
    db.execute('PRAGMA user_version = 2')

  async with make_manager(path) as manager:
    assert manager.stacks.all() == []
  with sqlite3.connect(path) as db:
    assert db.execute('PRAGMA user_version').fetchone() == (3,)
    tables = {row[0] for row in db.execute('SELECT name FROM sqlite_master')}
  assert {'stacks', 'stack_audit'} <= tables
