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
from tribulnation.engine.runtime.cells import LocalCell, attempt_cells
from tribulnation.engine.runtime.durable import MemoryStates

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
  """Every `task_state` row."""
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
    await durable.flush()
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
  """The store holds no write lock across an `await`: writes queued during a flush are all stored, in order."""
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


STATE = (Tally.name, 't', 'count')


async def test_writes_apply_in_order(tmp_path: Path):
  path = tmp_path / 'engine.db'
  async with Store(path):
    pass
  durable = TaskStates(path)
  durable[STATE] = '1'
  durable[STATE] = '2'
  del durable[STATE]
  durable[(Tally.name, 't', 'label')] = '"x"'
  await durable.flush()
  assert rows(path) == [(Tally.name, 't', 'label', '"x"')]
  durable[STATE] = '3'
  await durable.flush()
  assert durable.get(STATE) == '3'
  durable.close()


async def test_a_locked_database_delays_a_write_without_losing_it(tmp_path: Path):
  path = tmp_path / 'engine.db'
  async with Store(path):
    pass
  durable = TaskStates(path)
  holder = sqlite3.connect(path, isolation_level=None)
  holder.execute('BEGIN IMMEDIATE')
  durable[STATE] = '1'
  await asyncio.sleep(0.1)
  assert durable.get(STATE) is None
  holder.execute('COMMIT')
  holder.close()
  await durable.flush()
  assert rows(path) == [(*STATE, '1')]
  durable.close()


class Late(Process[BaseParams], name='durable-late'):
  """Writes a durable State in its cleanup, the last moment before it stops."""

  last = State[int](0, durable=True)

  async def run(self):
    self.last.set(1)
    await asyncio.Event().wait()

  async def shutdown(self, reason: Any):
    self.last.set(2)


async def test_a_purge_after_a_stop_leaves_no_value(tmp_path: Path):
  path = tmp_path / 'engine.db'
  durable = TaskStates(path)
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, durable=durable)
  async with Manager(runtime, Store(path)).register(Late) as manager:
    await manager.start(Late, 'l', actor='test')
    attempt = lambda: manager.runtime.tasks[Key(Late.name, 'l')].attempt
    await until(lambda: attempt() is not None and attempt().cells['last']() == 1)
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      purge = await client.delete(f'/api/task/{Late.name}/l?purge=true')
    assert purge.status_code == 204
  durable.close()
  assert rows(path) == []


class Deferred(dict[tuple[str, str, str], str]):
  """Durable values whose writes wait for `flush()`: a slow writer at its slowest."""

  def __init__(self):
    super().__init__()
    self.pending: list[tuple[tuple[str, str, str], str]] = []

  def __setitem__(self, key: tuple[str, str, str], value: str, /):
    self.pending.append((key, value))

  async def flush(self):
    for key, value in self.pending:
      super().__setitem__(key, value)
    self.pending.clear()


async def test_a_restart_restores_the_previous_attempts_last_write(tmp_path: Path):
  durable = Deferred()
  async with engine(tmp_path / 'engine.db', cast(Any, durable)) as manager:
    await manager.start(Tally, 't', actor='test')
    await until(lambda: value(manager, 'count') == 3)
    assert manager.runtime.tasks[KEY].attempts == 3


class Guarded(Process[BaseParams], name='durable-guarded'):
  """A durable State whose Derived value rejects a negative balance."""

  balance = State[int](0, durable=True)

  @Process.derived
  def checked(self) -> int:
    if self.balance() < 0:
      raise ValueError('negative balance')
    return self.balance()


async def test_a_set_a_derived_value_rejects_stores_nothing():
  durable = MemoryStates()
  members = Guarded.members.states
  cells = attempt_cells(
    members, process='Guarded', key=Key(Guarded.name, 'g'), durable=durable
  )
  balance = cells['balance']
  assert isinstance(balance, LocalCell)
  balance.set(5)
  with pytest.raises(ValueError, match='negative balance'):
    balance.set(-1)
  assert balance() == 5
  await durable.flush()
  restarted = attempt_cells(
    members, process='Guarded', key=Key(Guarded.name, 'g'), durable=durable
  )
  assert restarted['balance']() == 5


release = asyncio.Event()
"""Set to let a `Stubborn` run end on its next cancellation."""


class Stubborn(Process[BaseParams], name='durable-stubborn'):
  """Keeps setting a durable State, swallowing every cancellation until `release` is set."""

  stop_timeout = 0.1
  ticks = State[int](0, durable=True)

  async def run(self):
    while True:
      self.ticks.set(self.ticks() + 1)
      try:
        await asyncio.sleep(0.005)
      except asyncio.CancelledError:
        if release.is_set():
          raise


async def test_an_abandoned_run_stores_nothing_after_its_task_is_purged(
  tmp_path: Path,
):
  release.clear()
  path = tmp_path / 'engine.db'
  durable = TaskStates(path)
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, durable=durable)
  async with Manager(runtime, Store(path)).register(Stubborn) as manager:
    await manager.start(Stubborn, 's', actor='test')
    task = manager.runtime.tasks[Key(Stubborn.name, 's')]
    ticks = lambda: 0 if task.attempt is None else task.attempt.cells['ticks']()
    try:
      await until(lambda: ticks() > 0)
      transport = ASGITransport(app=manager_api(manager))
      async with AsyncClient(transport=transport, base_url='http://test') as client:
        purge = await client.delete(f'/api/task/{Stubborn.name}/s?purge=true')
      assert purge.status_code == 204
      after_purge = ticks()
      await until(lambda: ticks() > after_purge + 2)  # the abandoned run still sets
      await durable.flush()
      assert rows(path) == []
    finally:
      release.set()  # else the manager waits for the run forever
    await until(lambda: task.attempt is not None and not task.attempt.stuck)
  durable.close()
  assert rows(path) == []
