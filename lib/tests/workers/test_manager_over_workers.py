"""A manager over a coordinator: its store, HTTP API and control errors with worker processes (docs: internals/workers.md)."""

from typing_extensions import AsyncIterator, Callable
from pathlib import Path
import asyncio
import shutil
import sqlite3
import tempfile

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.cli.command import engine_command
from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.runtime import Key
from tribulnation.engine.workers import Coordinator

from procs import Bridge, Near, Tally

pytestmark = pytest.mark.asyncio

Fixture = tuple[Manager, AsyncClient]


@pytest_asyncio.fixture
async def api(tmp_path: Path) -> AsyncIterator[Fixture]:
  """A manager over a coordinator of two workers, and an HTTP client on its API."""
  directory = tempfile.mkdtemp(prefix='engine-', dir='/tmp')
  path = f'{directory}/c.sock'
  config = f'{directory}/engine.toml'
  with open(config, 'w') as f:
    f.write(f'[daemon]\ndb = "{tmp_path}/engine.db"\n')

  def command(index: int, incarnation: int) -> list[str]:
    return [
      *engine_command(),
      'worker',
      '--index',
      str(index),
      '--incarnation',
      str(incarnation),
      '--coordinator',
      path,
      '--socket',
      '',
      '--config',
      config,
    ]

  coordinator = Coordinator(2, path, command, waiting_timeout=5, auto_stop_grace=0.2)
  try:
    async with Manager(coordinator, Store(tmp_path / 'engine.db')) as manager:
      manager.register(Near, Bridge, Tally)
      transport = ASGITransport(app=manager_api(manager))
      async with AsyncClient(transport=transport, base_url='http://test') as client:
        yield manager, client
  finally:
    shutil.rmtree(directory, ignore_errors=True)


async def until(condition: Callable[[], bool], timeout: float = 10):
  """Wait until a condition holds."""
  async with asyncio.timeout(timeout):
    while not condition():
      await asyncio.sleep(0.01)


async def test_api_starts_tasks_on_workers_with_their_states(api: Fixture):
  manager, client = api

  resp = await client.post('/api/task/near/a')
  assert resp.status_code == 201

  async def near() -> dict:
    return (await client.get('/api/task/near/a')).json()

  await until(lambda: manager.runtime.tasks[('near', 'a')].status == 'running')
  await until(
    lambda: (
      (attempt := manager.runtime.tasks[('near', 'a')].attempt) is not None
      and bool(attempt.cells.get('source_pid'))
      and attempt.cells['source_pid'].value != 0
    )
  )
  body = await near()
  assert body['status'] == 'running'
  assert body['worker'] in (0, 1)
  assert body['states']['source_pid']['value'] == body['states']['pid']['value']
  tasks = (await client.get('/api/tasks')).json()
  assert {t['key']: t['worker'] for t in tasks} == {
    'near/a': body['worker'],
    'source/a': body['worker'],
  }


async def test_durable_states_are_stored_and_restored_by_workers(
  api: Fixture, tmp_path: Path
):
  manager, client = api

  def count() -> int | None:
    attempt = manager.runtime.tasks[Key('tally', 't')].attempt
    return (
      None
      if attempt is None or 'count' not in attempt.cells
      else attempt.cells['count'].value
    )

  await client.post('/api/task/tally/t')
  await until(lambda: count() == 3)
  await client.post('/api/task/tally/t/restart')
  await until(lambda: count() == 4)

  with sqlite3.connect(tmp_path / 'engine.db') as db:
    assert db.execute('SELECT task_id, name, value FROM task_state').fetchall() == [
      ('t', 'count', '4')
    ]


async def test_api_maps_placement_conflicts_to_409(api: Fixture):
  manager, client = api
  coordinator = manager.runtime
  assert isinstance(coordinator, Coordinator)
  await coordinator.start(Near, 'a', worker=0)
  await coordinator.start(Near, 'b', worker=1)

  # source/a and source/b can't move: near/a and near/b require them.
  resp = await client.post('/api/task/bridge/x')

  assert resp.status_code == 409
  detail = resp.json()['detail']
  assert 'must share a worker' in detail['message']
  assert detail['workers'] == {'source/a': 0, 'source/b': 1}


async def test_stop_through_the_api_records_the_cascade(api: Fixture):
  manager, client = api
  await client.post('/api/task/near/a')
  await until(lambda: manager.runtime.tasks[('near', 'a')].status == 'running')

  resp = await client.delete('/api/task/source/a?actor=test')

  assert resp.status_code == 204
  await manager.flush_store()
  logs = (await client.get('/api/task/near/a/logs')).json()
  assert 'stop near/a by test (requires source/a)' in [row['msg'] for row in logs]
  history = {
    t['key']: t['status'] for t in (await client.get('/api/tasks/history')).json()
  }
  assert history['near/a'] == 'stopped'
  assert history['source/a'] == 'stopped'


async def test_stacks_apply_and_pause_over_workers(api: Fixture):
  manager, client = api
  body = {'tasks': [{'process': 'source', 'id': 'a'}, {'process': 'near', 'id': 'a'}]}

  plan = (await client.put('/api/stacks/s', json=body)).json()['plan']
  assert [(s['action'], s['key']) for s in plan['steps']] == [
    ('create', 'source/a'),
    ('create', 'near/a'),
  ]
  applied = await client.put(
    '/api/stacks/s', json=body, params={'confirm': plan['token']}
  )

  assert applied.json()['result']['ok'] is True
  assert applied.json()['stack']['status'] == 'applied'
  await client.delete('/api/task/source/a?actor=test')
  assert manager.stacks.get('s').status == 'detached'
  assert manager.stacks.get('s').reason == 'source/a stopped by test'
