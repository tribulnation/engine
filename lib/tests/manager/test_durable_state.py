"""Durable States: kept in engine.db across attempts, manager restarts and re-applies; dropped when invalid or purged."""

from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing_extensions import Any, cast
import asyncio
import sqlite3

import pytest
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.store import LOG_ROWS_PER_INSERT, LogRecord
from tribulnation.engine.manager.task_state import TaskStates
from tribulnation.engine.process import BaseParams, Process, RestartPolicy, State
from tribulnation.engine.runtime import Key, LogEntry, Runtime

pytestmark = pytest.mark.asyncio


class TallyParams(BaseParams):
  """A label, to re-apply with other params."""

  label: str = 'a'


class Tally(Process[TallyParams], name='durable-tally'):
  """Counts its attempts in a durable State, failing until the count reaches 3; keeps its label."""

  restart = RestartPolicy(on='error', delay=0.01)
  count = State[int](0, durable=True)
  label = State[str]('a', durable=True)
  plain = State[int](0)

  async def run(self):
    self.label.set(self.params.label)
    self.count.set(self.count() + 1)
    self.plain.set(self.plain() + 1)
    if self.count() < 3:
      raise RuntimeError('again')
    await asyncio.Event().wait()


KEY = Key(Tally.name, 't')


async def until(condition: Callable[[], bool]):
  """Wait until a condition holds, failing after two seconds."""
  async with asyncio.timeout(2):
    while not condition():
      await asyncio.sleep(0.005)


def value(manager: Manager, name: str) -> Any:
  """A State's value in the task's current attempt, or None before it has one."""
  attempt = manager.runtime.tasks[KEY].attempt
  return None if attempt is None or name not in attempt.cells else attempt.cells[name]()


def rows(path: Path) -> list[tuple[str, str, str, str]]:
  """Every `task_state` row, without `updated_at`."""
  with sqlite3.connect(path) as db:
    return db.execute(
      'SELECT process, task_id, name, value FROM task_state ORDER BY name'
    ).fetchall()


def engine(path: Path, durable: TaskStates) -> Manager:
  """An in-process manager over `path`, its runtime writing durable States through `durable`."""
  runtime = Runtime(
    cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05, durable=durable
  )
  return Manager(runtime, Store(path)).register(Tally)


async def test_survives_attempt_restarts_manager_restarts_and_new_params(
  tmp_path: Path,
):
  path = tmp_path / 'engine.db'
  durable = TaskStates(path)
  async with engine(path, durable) as manager:
    await manager.start(Tally, 't', actor='test')
    await until(lambda: value(manager, 'count') == 3)
    assert value(manager, 'plain') == 1
    assert rows(path) == [(Tally.name, 't', 'count', '3')]
  durable.close()

  durable = TaskStates(path)
  async with engine(path, durable) as manager:
    await manager.start(Tally, 't', actor='test')
    await until(lambda: value(manager, 'count') == 4)
    await manager.restart(Tally, 't', {'label': 'b'}, actor='test')
    await until(lambda: value(manager, 'count') == 5)
    assert value(manager, 'plain') == 1
  durable.close()
  assert rows(path) == [
    (Tally.name, 't', 'count', '5'),
    (Tally.name, 't', 'label', '"b"'),
  ]


async def test_an_invalid_stored_value_is_dropped_with_a_warning(tmp_path: Path):
  path = tmp_path / 'engine.db'
  durable = TaskStates(path)
  async with engine(path, durable) as manager:
    durable[(Tally.name, 't', 'count')] = '"three"'
    await manager.start(Tally, 't', actor='test')
    await until(lambda: value(manager, 'count') == 3)
    await manager.flush_store()
    warnings = await manager.store.get_logs(Tally.name, 't', limit=10, level='WARNING')
  durable.close()
  assert [log['msg'].split(':')[0] for log in warnings] == ["durable State 'count'"]
  assert 'no longer validates' in warnings[0]['msg']
  assert rows(path) == [(Tally.name, 't', 'count', '3')]


async def test_purging_the_task_deletes_its_values(tmp_path: Path):
  path = tmp_path / 'engine.db'
  durable = TaskStates(path)
  async with engine(path, durable) as manager:
    durable[(Tally.name, 'other', 'count')] = '7'
    await manager.start(Tally, 't', actor='test')
    await until(lambda: value(manager, 'count') == 3)
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      purge = await client.delete(f'/api/task/{Tally.name}/t?purge=true')
    assert purge.status_code == 204
    assert rows(path) == [(Tally.name, 'other', 'count', '7')]
    await manager.start(Tally, 't', actor='test')
    await until(lambda: value(manager, 'count') == 3)
    assert manager.runtime.tasks[KEY].attempts == 3
  durable.close()


async def test_an_unchanged_set_writes_nothing(tmp_path: Path):
  path = tmp_path / 'engine.db'
  durable = TaskStates(path)
  async with engine(path, durable) as manager:
    await manager.start(Tally, 't', actor='test')
    await until(lambda: value(manager, 'count') == 3)
  durable.close()
  assert rows(path) == [(Tally.name, 't', 'count', '3')]


async def test_a_set_during_a_log_flush_neither_waits_nor_fails(tmp_path: Path):
  """The store holds no write lock across an `await`, so a `set()`, which blocks the loop, never waits for it."""
  path = tmp_path / 'engine.db'
  entry = LogEntry(
    ts=datetime.now(timezone.utc),
    process=Tally.name,
    id='t',
    attempt=1,
    level='INFO',
    logger='test',
    msg='line',
  )
  records = [LogRecord(entry=entry, start=1)] * (50 * LOG_ROWS_PER_INSERT)
  durable = TaskStates(path)
  async with Store(path) as store:
    flush = asyncio.create_task(store.insert_logs(records))
    await asyncio.sleep(0)
    sets = 0
    while not flush.done():
      sets += 1
      durable[(Tally.name, 't', 'count')] = str(sets)
      await asyncio.sleep(0)
    await flush
  durable.close()
  assert sets > 1
  assert rows(path) == [(Tally.name, 't', 'count', str(sets))]
  with sqlite3.connect(path) as db:
    assert db.execute('SELECT count(*) FROM task_logs').fetchone() == (len(records),)
