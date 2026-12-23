"""HTTP API: wire shapes, control endpoints, actors and error mapping."""

from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from decimal import Decimal
from typing_extensions import Any, cast
import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.states import StateFeed
from tribulnation.engine.manager.wire import (
  STATE_PREVIEW_CHARS,
  StateEvent,
  process_schema,
  state_value,
)
from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  RestartLimit,
  RestartPolicy,
  State,
  Stream,
)
from tribulnation.engine.runtime import ControlAction, LogEntry, Runtime, StateUpdate


class ApiParams(BaseParams):
  """Params with a required field."""

  market: str
  count: int = 1


class ApiProcess(Process[ApiParams], name='apiprocess'):
  """Blocks until stopped."""

  restart = RestartPolicy(on='error', limit=RestartLimit(max_restarts=3, within=60))
  ready = State[bool](False)
  size = State[Decimal](Decimal(0))
  secret = State[str]('', ui=False)
  ticks = Stream[int]()

  @Process.derived(ui=False)
  def doubled(self) -> Decimal:
    return 2 * self.size()

  @Process.rpc
  async def ping(self) -> str:
    return 'pong'

  async def run(self):
    self.ready.set(True)
    self.size.set(Decimal('2.50'))
    self.secret.set('hidden')
    await asyncio.Event().wait()


class Ticker(Process[BaseParams], name='ticker'):
  """Publishes three events on a shown and a hidden Stream, then blocks."""

  fills = Stream[Decimal](ui=True)
  book = Stream[int]()

  async def run(self):
    for n in range(3):
      self.book.publish(n)
      self.fills.publish(Decimal(n) / 2)
    await asyncio.Event().wait()


class NeedsApi(Process[BaseParams], name='needs-api'):
  """Requires `apiprocess/main`, which can't be auto-started."""

  @Handle.require(ApiProcess, when=ApiProcess.ready)
  def api(self) -> str:
    return 'main'

  async def run(self):
    await asyncio.Event().wait()


class WantsApi(Process[BaseParams], name='wants-api'):
  """Requires `apiprocess/main`, asking for `count=2`."""

  @Handle.require(ApiProcess)
  def api(self) -> tuple[str, ApiParams]:
    return 'main', ApiParams(market='m', count=2)

  async def run(self):
    await asyncio.Event().wait()


Fixture = tuple[Manager, AsyncClient]


@pytest_asyncio.fixture
async def api(tmp_path) -> AsyncIterator[Fixture]:
  """A manager with both processes, and an HTTP client on its API."""
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  async with Manager(runtime, Store(tmp_path / 'engine.db')).register(
    ApiProcess, NeedsApi
  ) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      yield manager, client


async def until(condition: Callable[[], bool]):
  """Wait until a condition holds, failing after two seconds."""
  async with asyncio.timeout(2):
    while not condition():
      await asyncio.sleep(0.005)


@pytest.mark.asyncio
async def test_start_returns_task_info_shape(api: Fixture):
  _, client = api
  resp = await client.post(
    '/api/task/apiprocess/btc', json={'params': {'market': 'hl::BTC', 'count': '2'}}
  )

  assert resp.status_code == 201
  body = resp.json()
  assert set(body) == {
    'process',
    'id',
    'key',
    'status',
    'params',
    'attempt',
    'start',
    'stop_reason',
    'error',
    'traceback',
    'started_at',
    'stopped_at',
    'states',
  }
  assert body['params'] == {'market': 'hl::BTC', 'count': 2}
  assert body['key'] == 'apiprocess/btc'
  assert body['start'] == 1


@pytest.mark.asyncio
async def test_start_errors_map_to_status_codes(api: Fixture):
  _, client = api
  invalid = await client.post('/api/task/apiprocess/btc', json={'params': {}})
  assert invalid.status_code == 422
  assert invalid.json()['detail'][0]['loc'] == ['market']

  unknown = await client.post('/api/task/nope/btc', json={'params': {}})
  assert unknown.status_code == 404

  ok = await client.post('/api/task/apiprocess/btc', json={'params': {'market': 'm'}})
  assert ok.status_code == 201
  again = await client.post(
    '/api/task/apiprocess/btc', json={'params': {'market': 'm'}}
  )
  assert again.status_code == 409

  unmet = await client.post('/api/task/needs-api/x')
  assert unmet.status_code == 409
  assert unmet.json()['detail']['missing'] == ['apiprocess/main']


@pytest.mark.asyncio
async def test_params_conflict_maps_to_409(api: Fixture):
  manager, client = api
  manager.register(WantsApi)
  ok = await client.post('/api/task/apiprocess/main', json={'params': {'market': 'm'}})
  assert ok.status_code == 201

  conflict = await client.post('/api/task/wants-api/x')
  assert conflict.status_code == 409
  detail = conflict.json()['detail']
  assert 'apiprocess/main: params conflict' in detail['message']
  assert detail['key'] == 'apiprocess/main'
  assert detail['running'] == {'market': 'm', 'count': 1}
  assert detail['requested'] == {'market': 'm', 'count': 2}


@pytest.mark.asyncio
async def test_restart_and_stop_are_attributed_to_actor(api: Fixture):
  manager, client = api
  actions: list[ControlAction] = []
  manager.runtime.events.control_handlers.append(actions.append)

  await client.post('/api/task/apiprocess/a?actor=me', json={'params': {'market': 'm'}})
  await until(
    lambda: getattr(manager.runtime.get(ApiProcess, 'a'), 'status', None) == 'running'
  )
  restarted = await client.post(
    '/api/task/apiprocess/a/restart', json={'params': {'market': 'n'}}
  )
  assert restarted.status_code == 200
  assert restarted.json()['params'] == {'market': 'n', 'count': 1}
  stopped = await client.delete('/api/task/apiprocess/a?actor=cli')
  assert stopped.status_code == 204

  assert [str(a) for a in actions] == [
    'start apiprocess/a by me',
    'restart apiprocess/a by api',
    'stop apiprocess/a by cli',
  ]
  await manager.flush_store()
  logs = (await client.get('/api/task/apiprocess/a/logs')).json()
  assert 'stop apiprocess/a by cli' in [log['msg'] for log in logs]
  assert set(logs[0]) == {'id', 'ts', 'start', 'attempt', 'level', 'logger', 'msg'}

  history = (await client.get('/api/task/apiprocess/a')).json()
  assert history['status'] == 'stopped'
  attempts = (await client.get('/api/task/apiprocess/a/attempts')).json()
  assert set(attempts[0]) == {
    'start',
    'attempt',
    'started_at',
    'ended_at',
    'error',
    'traceback',
    'log_count',
  }


@pytest.mark.asyncio
async def test_stop_unknown_process_is_404_unless_purging(api: Fixture):
  _, client = api
  assert (await client.delete('/api/task/nope/x')).status_code == 404
  assert (await client.delete('/api/task/nope/x?purge=true')).status_code == 204


@pytest.mark.asyncio
async def test_dashboard_page_urls_answer_the_app(tmp_path, monkeypatch):
  """A dashboard page URL answers `index.html`, so a deep link survives a reload; a missing asset or API route is still 404."""
  ui = tmp_path / 'ui'
  (ui / '_app').mkdir(parents=True)
  (ui / 'index.html').write_text('the app')
  (ui / '_app' / 'app.js').write_text('code')
  monkeypatch.setattr('tribulnation.engine.manager.api.UI_DIR', ui)
  runtime = Runtime(cast(Any, None))
  async with Manager(runtime, Store(tmp_path / 'engine.db')) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      for page in (
        '/',
        '/tasks',
        '/tasks/apiprocess/a.b%3Fc%20d',
        '/stacks/x?tab=history',
      ):
        assert (await client.get(page)).text == 'the app', page
      assert (await client.get('/_app/app.js')).text == 'code'
      assert (await client.get('/_app/gone.js')).status_code == 404
      assert (await client.get('/api/nope')).status_code == 404
      assert (await client.post('/tasks')).status_code == 405


@pytest.mark.asyncio
async def test_processes_describe_members_and_restart_limit(api: Fixture):
  _, client = api
  processes = {p['name']: p for p in (await client.get('/api/processes')).json()}

  api_process = processes['apiprocess']
  assert api_process['restart'] == {
    'on': 'error',
    'delay': 0.0,
    'max_attempts': None,
    'limit': {'max_restarts': 3, 'within': 60.0},
    'backoff': 1.0,
    'max_delay': None,
    'reset_after': 60.0,
  }
  assert (api_process['states'], api_process['streams'], api_process['rpcs']) == (
    [
      {'name': 'ready', 'ui': True, 'derived': False},
      {'name': 'size', 'ui': True, 'derived': False},
      {'name': 'secret', 'ui': False, 'derived': False},
      {'name': 'doubled', 'ui': False, 'derived': True},
    ],
    ['ticks'],
    ['ping'],
  )
  assert api_process['description'] == 'Blocks until stopped.'
  assert processes['needs-api']['requirements'] == [
    {'name': 'api', 'process': 'apiprocess', 'all': False}
  ]
  assert 'worker' not in api_process


def test_websocket_publishes_snapshot_updates_and_control(tmp_path):
  from starlette.testclient import TestClient

  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  manager = Manager(runtime, Store(tmp_path / 'engine.db')).register(ApiProcess)
  with TestClient(manager_api(manager)) as client:
    portal = client.portal
    assert portal is not None
    portal.call(manager.__aenter__)
    try:
      with client.websocket_connect('/api/ws') as ws:
        snapshot = ws.receive_json()
        stacks = ws.receive_json()
        client.post('/api/task/apiprocess/w?actor=ws', json={'params': {'market': 'm'}})
        events = [ws.receive_json() for _ in range(3)]
    finally:
      portal.call(manager.__aexit__, None, None, None)

  assert snapshot['t'] == 'snapshot'
  assert set(snapshot) == {'t', 'tasks', 'processes', 'health', 'history'}
  assert stacks == {'t': 'stacks', 'data': []}
  by_type = {event['t']: event for event in events}
  assert set(by_type) == {'task_update', 'log', 'control'}
  assert by_type['task_update']['data']['key'] == 'apiprocess/w'
  assert by_type['log']['entry']['msg'] == 'start apiprocess/w by ws'
  assert (by_type['log']['entry']['start'], by_type['log']['entry']['attempt']) == (
    1,
    0,
  )
  assert by_type['task_update']['data']['start'] == 1
  control = by_type['control']['data']
  assert (control['action'], control['key'], control['actor']) == (
    'start',
    'apiprocess/w',
    'ws',
  )


def test_process_schema_uses_pydantic_model_schema():
  schema = process_schema(ApiProcess)

  assert schema['properties']['market']['type'] == 'string'
  assert schema['properties']['count']['default'] == 1
  assert schema['required'] == ['market']


@pytest.mark.asyncio
async def test_live_task_data_includes_ui_states(api: Fixture):
  manager, client = api
  await client.post('/api/task/apiprocess/s', json={'params': {'market': 'm'}})
  await until(
    lambda: getattr(manager.runtime.get(ApiProcess, 's'), 'status', None) == 'running'
  )

  body = (await client.get('/api/task/apiprocess/s')).json()
  assert set(body['states']) == {'ready', 'size'}
  assert body['states']['ready']['value'] is True
  assert body['states']['size'] == {
    'value': '2.50',
    'updated_at': body['states']['size']['updated_at'],
    'truncated': False,
  }
  listed = (await client.get('/api/tasks')).json()
  assert listed[0]['states']['size']['value'] == '2.50'

  await client.delete('/api/task/apiprocess/s')
  await manager.flush_store()
  history = (await client.get('/api/tasks/history')).json()
  assert 'states' not in history[0]


def test_state_values_are_json_or_truncated_previews():
  assert state_value({'d': Decimal('1.5'), 'n': float('nan')}) == (
    {'d': '1.5', 'n': 'NaN'},
    False,
  )
  assert state_value(object())[0].startswith('<object object')
  assert state_value(Decimal('5.926E+4')) == ('59260', False)
  assert state_value({'px': [Decimal('1.50E-7')]}) == ({'px': ['0.000000150']}, False)
  preview, truncated = state_value(list(range(2000)))
  assert truncated
  assert preview.startswith('[0,1,2,')
  assert len(preview) == STATE_PREVIEW_CHARS + 1


@pytest.mark.asyncio
async def test_state_feed_throttles_to_the_latest_value():
  published: list[StateEvent] = []
  listening = True
  feed = StateFeed(
    published.append, listening=lambda: listening, start=lambda p, i: 3, interval=0.05
  )

  def update(value: int, name: str = 'x') -> StateUpdate:
    return StateUpdate('p', 'a', 1, name, value, datetime.now(timezone.utc))

  feed.updated(update(1))
  await until(lambda: len(published) == 1)
  for value in range(2, 10):
    feed.updated(update(value))
  feed.updated(update(0, 'y'))
  assert len(published) == 1
  await until(lambda: len(published) == 3)
  assert [(e['name'], e['value']) for e in published] == [
    ('x', 1),
    ('x', 9),
    ('y', 0),
  ]
  assert (published[0]['key'], published[0]['start'], published[0]['t']) == (
    'p/a',
    3,
    'state',
  )
  await until(lambda: feed.flusher is None)

  listening = False
  feed.updated(update(10))
  assert feed.pending == {}
  assert feed.flusher is None


def test_websocket_publishes_state_events(tmp_path):
  from starlette.testclient import TestClient

  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  manager = Manager(runtime, Store(tmp_path / 'engine.db')).register(ApiProcess)
  with TestClient(manager_api(manager, state_interval=0.01)) as client:
    portal = client.portal
    assert portal is not None
    portal.call(manager.__aenter__)
    try:
      with client.websocket_connect('/api/ws') as ws:
        ws.receive_json()
        client.post('/api/task/apiprocess/w', json={'params': {'market': 'm'}})
        states: dict[str, Any] = {}
        while states.get('size', {}).get('value') != '2.50':
          event = ws.receive_json()
          if event['t'] == 'state':
            states[event['name']] = event
      with client.websocket_connect('/api/ws') as ws:
        snapshot = ws.receive_json()
    finally:
      portal.call(manager.__aexit__, None, None, None)

  assert set(states) == {'ready', 'size'}
  assert set(states['size']) == {
    't',
    'key',
    'start',
    'attempt',
    'name',
    'value',
    'updated_at',
    'truncated',
  }
  assert (
    states['size']['key'],
    states['size']['start'],
    states['size']['attempt'],
  ) == (
    'apiprocess/w',
    1,
    1,
  )
  assert snapshot['tasks'][0]['states']['ready']['value'] is True


def test_websocket_forwards_only_selected_ui_streams(tmp_path):
  from starlette.testclient import TestClient

  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  manager = Manager(runtime, Store(tmp_path / 'engine.db')).register(Ticker)
  with TestClient(manager_api(manager)) as client:
    portal = client.portal
    assert portal is not None
    portal.call(manager.__aenter__)
    try:
      with (
        client.websocket_connect('/api/ws?streams=ticker/*:fills') as selected,
        client.websocket_connect('/api/ws?streams=ticker/other:*') as other,
        client.websocket_connect('/api/ws') as plain,
      ):
        for ws in (selected, other, plain):
          assert ws.receive_json()['t'] == 'snapshot'
        client.post('/api/task/ticker/a')
        streamed: list[Any] = []
        while len(streamed) < 3:
          event = selected.receive_json()
          if event['t'] == 'stream':
            streamed.append(event)
        client.delete('/api/task/ticker/a')
        seen: dict[str, list[str]] = {'other': [], 'plain': []}
        for name, ws in (('other', other), ('plain', plain)):
          while 'task_end' not in seen[name]:
            seen[name].append(ws.receive_json()['t'])
    finally:
      portal.call(manager.__aexit__, None, None, None)

  assert [(e['key'], e['name'], e['data']) for e in streamed] == [
    ('ticker/a', 'fills', '0'),
    ('ticker/a', 'fills', '0.5'),
    ('ticker/a', 'fills', '1'),
  ]
  assert set(streamed[0]) == {
    't',
    'key',
    'start',
    'attempt',
    'name',
    'data',
    'ts',
    'truncated',
  }
  assert (streamed[0]['start'], streamed[0]['attempt']) == (1, 1)
  assert 'stream' not in seen['other'] and 'stream' not in seen['plain']


@pytest.mark.asyncio
async def test_logs_after_follow_new_rows_in_order(api: Fixture):
  manager, client = api
  await client.post('/api/task/apiprocess/a', json={'params': {'market': 'm'}})
  await client.post('/api/task/apiprocess/a/restart', json=None)
  await client.delete('/api/task/apiprocess/a')
  await manager.flush_store()
  rows = (await client.get('/api/task/apiprocess/a/logs')).json()
  assert len(rows) >= 3
  first = rows[0]['id']

  after = (await client.get(f'/api/task/apiprocess/a/logs?after={first}')).json()
  one = (await client.get(f'/api/task/apiprocess/a/logs?after={first}&limit=1')).json()
  last = rows[-1]['id']
  none = (await client.get(f'/api/task/apiprocess/a/logs?after={last}')).json()

  assert [r['id'] for r in after] == [r['id'] for r in rows[1:]]
  assert [r['id'] for r in one] == [rows[1]['id']]
  assert none == []


@pytest.mark.asyncio
async def test_log_reads_and_counts_include_lines_still_queued(api: Fixture):
  manager, client = api
  await client.post('/api/task/apiprocess/a', json={'params': {'market': 'm'}})
  await until(
    lambda: getattr(manager.runtime.get(ApiProcess, 'a'), 'status', None) == 'running'
  )
  await client.delete('/api/task/apiprocess/a')
  await manager.flush_store()
  manager.recorder.logs = manager.recorder.logs.model_copy(
    update={'batch_interval': 60}
  )
  history = (await client.get('/api/tasks/history')).json()[0]['log_count']
  attempt = (await client.get('/api/task/apiprocess/a/attempts')).json()[-1][
    'log_count'
  ]

  def log(msg: str):
    manager.recorder.logged(
      LogEntry(
        ts=datetime.now(timezone.utc),
        process='apiprocess',
        id='a',
        attempt=1,
        level='INFO',
        logger='test',
        msg=msg,
      )
    )

  # Each read flushes on its own.
  log('one')
  assert (await client.get('/api/tasks/history')).json()[0]['log_count'] == history + 1
  log('two')
  attempts = (await client.get('/api/task/apiprocess/a/attempts')).json()
  assert attempts[-1]['log_count'] == attempt + 2
  log('three')
  rows = (await client.get('/api/task/apiprocess/a/logs')).json()
  assert rows[-1]['msg'] == 'three'
