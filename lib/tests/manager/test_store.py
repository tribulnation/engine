"""Store: log paging and retention, recovery on reopen, and legacy schema migration."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing_extensions import Any
import sqlite3

import pytest

from tribulnation.engine.manager.store import (
  JOURNAL_SIZE_LIMIT,
  WAL_AUTOCHECKPOINT,
  AttemptRecord,
  LogRecord,
  Store,
)
from tribulnation.engine.process import BaseParams, TaskInfo
from tribulnation.engine.runtime import LogEntry

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def log_entry(
  n: int, level: str = 'INFO', *, start: int | None = 1, attempt: int = 1
) -> LogRecord:
  """A log record of task `process/task`, `n` seconds after T0."""
  entry = LogEntry(
    ts=T0 + timedelta(seconds=n),
    process='process',
    id='task',
    attempt=attempt,
    level=level,
    logger='test',
    msg=f'msg-{n}',
  )
  return LogRecord(entry=entry, start=start)


class Params(BaseParams):
  """Params with one field."""

  market: str = 'BTC'


BASE = TaskInfo(
  process='worker',
  id='one',
  params=Params(),
  status='running',
  attempt=1,
  stop_reason=None,
  error=None,
  traceback=None,
  started_at=T0,
  stopped_at=None,
)


def task_info(**changes: Any) -> TaskInfo:
  """A task snapshot of `worker/one`, with some fields changed."""
  return replace(BASE, **changes)


async def pragmas(store: Store) -> dict[str, Any]:
  """The journal and checkpoint settings of the store's connection."""
  names = ('journal_mode', 'synchronous', 'wal_autocheckpoint', 'journal_size_limit')
  values = {}
  for name in names:
    async with store.conn.execute(f'PRAGMA {name}') as cur:
      row = await cur.fetchone()
    assert row is not None
    values[name] = row[0]
  return values


@pytest.mark.asyncio
async def test_open_sets_wal_and_checkpoint_pragmas(tmp_path):
  async with Store(tmp_path / 'engine.db') as store:
    assert await pragmas(store) == {
      'journal_mode': 'wal',
      'synchronous': 1,  # NORMAL
      'wal_autocheckpoint': WAL_AUTOCHECKPOINT,
      'journal_size_limit': JOURNAL_SIZE_LIMIT,
    }


@pytest.mark.asyncio
async def test_logs_page_newest_entries_chronologically(tmp_path):
  async with Store(tmp_path / 'engine.db') as store:
    await store.insert_logs([log_entry(n) for n in range(1, 5)])

    page = await store.get_logs('process', 'task', limit=2)
    assert [row['msg'] for row in page] == ['msg-3', 'msg-4']
    assert page[0]['attempt'] == 1

    older = await store.get_logs('process', 'task', limit=2, before=page[0]['id'])
    assert [row['msg'] for row in older] == ['msg-1', 'msg-2']


@pytest.mark.asyncio
async def test_prune_logs_keeps_each_level_cap_per_task(tmp_path):
  async with Store(tmp_path / 'engine.db') as store:
    await store.insert_logs(
      [
        log_entry(1, 'DEBUG'),
        log_entry(2, 'DEBUG'),
        log_entry(3, 'DEBUG'),
        log_entry(4, 'ERROR'),
        log_entry(5, 'ERROR'),
      ]
    )

    await store.prune_logs({'debug': 1, 'error': 2})

    page = await store.get_logs('process', 'task', limit=10)
    assert [(row['level'], row['msg']) for row in page] == [
      ('DEBUG', 'msg-3'),
      ('ERROR', 'msg-4'),
      ('ERROR', 'msg-5'),
    ]


@pytest.mark.asyncio
async def test_task_round_trips_task_info_fields(tmp_path):
  async with Store(tmp_path / 'engine.db') as store:
    await store.upsert_task(
      task_info(status='error', stop_reason='error', error='E: x', traceback='tb'),
      start=2,
    )
    row = await store.get_task('worker', 'one')

  assert row is not None
  assert row['key'] == 'worker/one'
  assert row['params'] == {'market': 'BTC'}
  assert (row['status'], row['stop_reason'], row['error'], row['traceback']) == (
    'error',
    'error',
    'E: x',
    'tb',
  )
  assert row['started_at'] == T0
  assert row['start'] == 2
  assert row['log_count'] == 0


@pytest.mark.asyncio
async def test_reopening_store_recovers_interrupted_tasks_and_attempts(tmp_path):
  """A previous engine's active task cannot stay stuck forever."""
  path = tmp_path / 'engine.db'
  async with Store(path) as store:
    await store.upsert_task(task_info(status='stopping'), start=1)
    await store.upsert_attempt(
      AttemptRecord(process='worker', id='one', start=1, attempt=1, started_at=T0)
    )
  async with Store(path) as store:
    row = await store.get_task('worker', 'one')
    attempts = await store.get_attempts('worker', 'one')

  assert row is not None
  assert row['status'] == 'stopped'
  assert row['stopped_at'] is not None
  assert attempts[0]['ended_at'] is not None


LEGACY_SCHEMA = """
CREATE TABLE tasks (
    process TEXT NOT NULL, run_id TEXT NOT NULL, worker TEXT NOT NULL,
    args TEXT NOT NULL, status TEXT NOT NULL, state TEXT, error TEXT,
    started_at TEXT NOT NULL, stopped_at TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (process, run_id)
);
CREATE TABLE task_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, process TEXT NOT NULL,
    run_id TEXT NOT NULL, ts TEXT NOT NULL, level TEXT NOT NULL,
    logger TEXT NOT NULL, msg TEXT NOT NULL
);
CREATE INDEX idx_task_logs_task ON task_logs (process, run_id, id);
CREATE INDEX idx_task_logs_task_level ON task_logs (process, run_id, level, id);
CREATE TABLE task_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, process TEXT NOT NULL,
    run_id TEXT NOT NULL, attempt INTEGER NOT NULL, started_at TEXT NOT NULL,
    ended_at TEXT, error TEXT, traceback TEXT,
    UNIQUE (process, run_id, attempt)
);
"""


def legacy_db(path) -> None:
  """A database as written by the pre-v2 manager."""
  ts = T0.isoformat()
  with sqlite3.connect(path) as db:
    db.executescript(LEGACY_SCHEMA)
    db.executemany(
      'INSERT INTO tasks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
      [
        (
          'maker',
          'sol',
          'Maker',
          '{"market": "SOL"}',
          'error',
          'x',
          'E: boom',
          ts,
          ts,
          3,
        ),
        (
          'old',
          'a',
          'Old',
          '{"args": [], "kwargs": {"n": 1}}',
          'running',
          None,
          None,
          ts,
          None,
          1,
        ),
      ],
    )
    db.execute(
      "INSERT INTO task_logs (process, run_id, ts, level, logger, msg) VALUES ('maker', 'sol', ?, 'INFO', 'l', 'hello')",
      (ts,),
    )
    db.execute(
      "INSERT INTO task_attempts (process, run_id, attempt, started_at, ended_at, error, traceback) VALUES ('maker', 'sol', 1, ?, ?, 'E: boom', 'tb')",
      (ts, ts),
    )


@pytest.mark.asyncio
async def test_legacy_database_is_migrated(tmp_path):
  path = tmp_path / 'engine.db'
  legacy_db(path)

  async with Store(path) as store:
    maker = await store.get_task('maker', 'sol')
    old = await store.get_task('old', 'a')
    logs = await store.get_logs('maker', 'sol', limit=10)
    attempts = await store.get_attempts('maker', 'sol')
    await store.upsert_task(
      task_info(started_at=None, status='starting', attempt=0), start=1
    )
    await store.insert_logs([log_entry(1)])

  assert maker is not None and old is not None
  assert maker['params'] == {'market': 'SOL'}
  assert (maker['status'], maker['attempt'], maker['error']) == ('error', 3, 'E: boom')
  assert maker['log_count'] == 1
  assert old['params'] == {'n': 1}
  assert old['status'] == 'stopped'
  assert [(log['msg'], log['start'], log['attempt']) for log in logs] == [
    ('hello', 1, None)
  ]
  assert [(a['start'], a['attempt'], a['traceback']) for a in attempts] == [
    (1, 1, 'tb')
  ]
  assert (maker['start'], old['start']) == (1, 1)

  with sqlite3.connect(path) as db:
    assert db.execute('PRAGMA user_version').fetchone() == (3,)
    columns = {row[1] for row in db.execute('PRAGMA table_info(tasks)')}
  assert 'run_id' not in columns and 'worker' not in columns

  async with Store(path) as store:
    assert await store.get_task('maker', 'sol') is not None
