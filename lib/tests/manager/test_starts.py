"""Start numbers: schema v2 migration, numbering across restarts and reopens, log filters."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing_extensions import Any, cast
import asyncio
import sqlite3

import pytest
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.recorder import AttemptTracker
from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  State,
  Status,
  TaskInfo,
)
from tribulnation.engine.runtime import Runtime

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()

V1_SCHEMA = """
CREATE TABLE tasks (
    process TEXT NOT NULL, task_id TEXT NOT NULL, params TEXT NOT NULL,
    status TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 0, stop_reason TEXT,
    error TEXT, traceback TEXT, started_at TEXT, stopped_at TEXT,
    PRIMARY KEY (process, task_id)
);
CREATE TABLE task_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, process TEXT NOT NULL,
    task_id TEXT NOT NULL, attempt INTEGER, ts TEXT NOT NULL, level TEXT NOT NULL,
    logger TEXT NOT NULL, msg TEXT NOT NULL
);
CREATE INDEX idx_task_logs_task ON task_logs (process, task_id, id);
CREATE INDEX idx_task_logs_task_level ON task_logs (process, task_id, level, id);
CREATE TABLE task_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, process TEXT NOT NULL,
    task_id TEXT NOT NULL, attempt INTEGER NOT NULL, started_at TEXT NOT NULL,
    ended_at TEXT, error TEXT, traceback TEXT,
    UNIQUE (process, task_id, attempt)
);
CREATE INDEX idx_task_attempts_task ON task_attempts (process, task_id);
PRAGMA user_version = 1;
"""


def v1_db(path: Path):
  """A database as written by the version 1 manager."""
  with sqlite3.connect(path) as db:
    db.executescript(V1_SCHEMA)
    db.execute(
      "INSERT INTO tasks VALUES ('maker', 'sol', '{}', 'error', 2, 'error', 'E: 2', 'tb2', ?, ?)",
      (T0, T0),
    )
    db.executemany(
      'INSERT INTO task_logs (process, task_id, attempt, ts, level, logger, msg) VALUES (?, ?, ?, ?, ?, ?, ?)',
      [
        ('maker', 'sol', 1, T0, 'INFO', 'l', 'one'),
        ('maker', 'sol', 2, T0, 'ERROR', 'l', 'two'),
        ('gone', 'x', 1, T0, 'INFO', 'l', 'orphan'),
      ],
    )
    db.executemany(
      'INSERT INTO task_attempts (process, task_id, attempt, started_at, ended_at, error, traceback) VALUES (?, ?, ?, ?, ?, ?, ?)',
      [
        ('maker', 'sol', 1, T0, T0, 'E: 1', 'tb1'),
        ('maker', 'sol', 2, T0, T0, 'E: 2', 'tb2'),
      ],
    )


@pytest.mark.asyncio
async def test_v1_database_is_migrated_to_start_one(tmp_path):
  path = tmp_path / 'engine.db'
  v1_db(path)

  async with Store(path) as store:
    task = await store.get_task('maker', 'sol')
    attempts = await store.get_attempts('maker', 'sol')
    logs = await store.get_logs('maker', 'sol', limit=10, start=1, attempt=2)
    orphan = await store.get_logs('gone', 'x', limit=10)
    starts = await store.last_starts()

  assert task is not None and task['start'] == 1
  assert [(a['start'], a['attempt'], a['error'], a['log_count']) for a in attempts] == [
    (1, 2, 'E: 2', 1),
    (1, 1, 'E: 1', 1),
  ]
  assert [log['msg'] for log in logs] == ['two']
  assert [(log['msg'], log['start']) for log in orphan] == [('orphan', None)]
  assert starts == {('maker', 'sol'): 1}

  with sqlite3.connect(path) as db:
    assert db.execute('PRAGMA user_version').fetchone() == (3,)
    indexes = {row[1] for row in db.execute('PRAGMA index_list(task_logs)')}
    tables = {
      row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
  assert 'idx_task_logs_attempt' not in indexes
  assert 'task_attempts_v1' not in tables


async def until(condition: Callable[[], bool]):
  """Wait until a condition holds, failing after two seconds."""
  async with asyncio.timeout(2):
    while not condition():
      await asyncio.sleep(0.005)


def runtime() -> Runtime:
  """A runtime with short timeouts and no SDK."""
  return Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)


class Source(Process[BaseParams], name='starts-source'):
  """Auto-startable: ready once running."""

  ready = State[bool](False)

  async def run(self):
    self.log.info('source up')
    self.ready.set(True)
    await asyncio.Event().wait()


class Sink(Process[BaseParams], name='starts-sink'):
  """Requires `starts-source/main`; recovers when it's lost."""

  @Handle.require(Source, when=Source.ready)
  def source(self) -> str:
    return 'main'

  async def run(self):
    self.log.info('sink up')
    await asyncio.Event().wait()


def status(rt: Runtime, process: type[Process[Any]], id: str) -> str | None:
  """A task's status, if it exists."""
  info = rt.get(process, id)
  return None if info is None else info.status


@pytest.mark.asyncio
async def test_starts_continue_across_restarts_and_manager_reopen(tmp_path):
  path = tmp_path / 'engine.db'
  rt = runtime()
  async with Manager(rt, Store(path)) as manager:
    await manager.start(Source, 'a')
    await until(lambda: status(rt, Source, 'a') == 'running')
    await manager.restart(Source, 'a')
    await until(lambda: status(rt, Source, 'a') == 'running')
    await manager.stop(Source, 'a')
    await manager.flush_store()

  rt = runtime()
  async with Manager(rt, Store(path)) as manager:
    await manager.start(Source, 'a')
    await until(lambda: status(rt, Source, 'a') == 'running')
    await manager.flush_store()
    task = await manager.store.get_task(Source.name, 'a')
    attempts = await manager.store.get_attempts(Source.name, 'a')
    second = await manager.store.get_logs(Source.name, 'a', limit=50, start=2)

  assert task is not None and task['start'] == 3
  assert [(a['start'], a['attempt']) for a in attempts] == [(3, 1), (2, 1), (1, 1)]
  assert [a['log_count'] for a in attempts] == [1, 2, 1]
  assert {log['start'] for log in second} == {2}
  assert [log['msg'] for log in second] == [
    'restart starts-source/a by api',
    'source up',
    'stop starts-source/a by api',
  ]


@pytest.mark.asyncio
async def test_auto_start_is_a_start_and_recovery_is_an_attempt(tmp_path):
  rt = runtime()
  async with Manager(rt, Store(tmp_path / 'engine.db')) as manager:
    await manager.start(Sink, 'x')
    await until(lambda: status(rt, Sink, 'x') == 'running')
    # Restarting the source makes the sink lose it and recover within its start.
    await manager.restart(Source, 'main')
    await until(
      lambda: (
        (info := rt.get(Sink, 'x')) is not None
        and (info.attempt, info.status) == (2, 'running')
      )
    )
    await manager.flush_store()
    sink = await manager.store.get_attempts(Sink.name, 'x')
    source = await manager.store.get_attempts(Source.name, 'main')
    recovered = await manager.store.get_logs(
      Sink.name, 'x', limit=50, start=1, attempt=2
    )

  assert [(a['start'], a['attempt']) for a in sink] == [(1, 2), (1, 1)]
  assert [(a['start'], a['attempt']) for a in source] == [(2, 1), (1, 1)]
  assert [log['msg'] for log in recovered] == ['sink up']


@pytest.mark.asyncio
async def test_api_filters_logs_by_start_and_attempt(tmp_path):
  rt = runtime()
  async with Manager(rt, Store(tmp_path / 'engine.db')).register(Source) as manager:
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      started = (await client.post('/api/task/starts-source/f')).json()
      await until(lambda: status(rt, Source, 'f') == 'running')
      restarted = (await client.post('/api/task/starts-source/f/restart')).json()
      await until(lambda: status(rt, Source, 'f') == 'running')
      await manager.flush_store()

      url = '/api/task/starts-source/f'
      everything = (await client.get(f'{url}/logs')).json()
      first = (await client.get(f'{url}/logs', params={'start': 1})).json()
      run = (await client.get(f'{url}/logs', params={'start': 2, 'attempt': 1})).json()
      attempts = (await client.get(f'{url}/attempts')).json()
      task = (await client.get(url)).json()

  assert (started['start'], restarted['start'], task['start']) == (1, 2, 2)
  assert {(log['start'], log['attempt']) for log in everything} == {
    (1, 0),
    (1, 1),
    (2, 0),
    (2, 1),
  }
  assert [log['msg'] for log in first] == [
    'start starts-source/f by api',
    'source up',
  ]
  assert [log['msg'] for log in run] == ['source up']
  assert [(a['start'], a['attempt'], a['log_count']) for a in attempts] == [
    (2, 1, 1),
    (1, 1, 1),
  ]


def snapshot(status: Status, attempt: int, **extra: Any) -> TaskInfo:
  """A snapshot of `p/i`."""
  base = TaskInfo(
    process='p',
    id='i',
    params=BaseParams(),
    status=status,
    attempt=attempt,
    stop_reason=None,
    error=None,
    traceback=None,
    started_at=None if attempt == 0 else datetime.now(timezone.utc),
    stopped_at=None,
  )
  return replace(base, **extra)


def test_tracker_numbers_each_new_task_record_from_the_stored_start():
  tracker = AttemptTracker(starts={('p', 'i'): 4})
  steps = [
    snapshot('starting', 0),
    snapshot('running', 1),
    snapshot('stopped', 1),
    # A start stopped before its first attempt ran: one start, not two.
    snapshot('starting', 0),
    snapshot('stopped', 0),
    snapshot('starting', 0),
    snapshot('waiting', 1),
  ]
  records = [record for step in steps for record in tracker.update(step)]

  assert [(r.start, r.attempt, r.ended_at is not None) for r in records] == [
    (5, 1, False),
    (5, 1, True),
    (7, 1, False),
  ]
  assert tracker.start('p', 'i') == 7
  assert tracker.start('p', 'other') == 0
