"""Manager: configured tasks, persisted snapshots, attempts and attributed control logs."""

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timezone
from typing_extensions import Any, cast
import asyncio

import pytest

from tribulnation.engine.config import EngineConfig, TaskConfig
from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.recorder import AttemptTracker
from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  RestartPolicy,
  State,
  Status,
  StopReason,
  TaskInfo,
)
from tribulnation.engine.runtime import Runtime

stop_order: list[str] = []


@pytest.fixture(autouse=True)
def clear_stop_order():
  stop_order.clear()


async def until(condition: Callable[[], bool]):
  """Wait until a condition holds, failing after two seconds."""
  async with asyncio.timeout(2):
    while not condition():
      await asyncio.sleep(0.005)


def runtime() -> Runtime:
  """A runtime with short timeouts and no SDK."""
  return Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)


class Dependency(Process[BaseParams], name='mgr-dependency'):
  """Auto-startable: no params."""

  ready = State[bool](False)

  async def run(self):
    self.ready.set(True)
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    stop_order.append('dependency')


class Dependent(Process[BaseParams], name='mgr-dependent'):
  """Requires `mgr-dependency/main`."""

  @Handle.require(Dependency, when=Dependency.ready)
  def dependency(self) -> str:
    return 'main'

  async def run(self):
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    stop_order.append('dependent')


class Failing(Process[BaseParams], name='mgr-failing'):
  """Fails every attempt; restarted once."""

  restart = RestartPolicy(on='error', delay=0.01, max_attempts=2)

  async def run(self):
    raise RuntimeError('boom')


@pytest.mark.asyncio
async def test_configured_tasks_start_as_config_and_stop_in_order(tmp_path):
  rt = runtime()
  store = Store(tmp_path / 'engine.db')
  config = EngineConfig(tasks=[TaskConfig(process=Dependent.name, id='main')])

  manager = Manager(rt, store, config).register(Dependent)
  async with manager:
    await until(lambda: [i.status for i in rt.list()] == ['running', 'running'])
    assert set(manager.processes) == {Dependent.name, Dependency.name}

  assert stop_order == ['dependent', 'dependency']
  async with Store(tmp_path / 'engine.db') as reopened:
    rows = {row['key']: row for row in await reopened.list_tasks()}
    logs = await reopened.get_logs(Dependent.name, 'main', limit=50)
    dep_logs = await reopened.get_logs(Dependency.name, 'main', limit=50)

  assert {key: row['status'] for key, row in rows.items()} == {
    'mgr-dependent/main': 'stopped',
    'mgr-dependency/main': 'stopped',
  }
  messages = [log['msg'] for log in logs]
  assert 'start mgr-dependent/main by config' in messages
  dep_messages = [log['msg'] for log in dep_logs]
  assert 'auto-start mgr-dependency/main by mgr-dependent/main' in dep_messages


@pytest.mark.asyncio
async def test_attempts_are_recorded_with_errors_and_tracebacks(tmp_path):
  rt = runtime()
  async with Manager(rt, Store(tmp_path / 'engine.db')) as manager:
    info = await manager.start(Failing, 'x', actor='test')
    assert info.status == 'starting'
    await rt.wait()
    await manager.flush_store()
    attempts = await manager.store.get_attempts(Failing.name, 'x')
    row = await manager.store.get_task(Failing.name, 'x')

  assert [(a['start'], a['attempt']) for a in attempts] == [(1, 2), (1, 1)]
  assert all(a['error'] == 'RuntimeError: boom' for a in attempts)
  assert all('RuntimeError' in (a['traceback'] or '') for a in attempts)
  assert all(a['ended_at'] is not None for a in attempts)
  assert row is not None
  assert (row['status'], row['attempt'], row['stop_reason']) == ('error', 2, 'error')


@pytest.mark.asyncio
async def test_manager_resolves_names_and_rejects_unknown(tmp_path):
  rt = runtime()
  async with Manager(rt, Store(tmp_path / 'engine.db')).register(Dependency) as manager:
    info = await manager.start('mgr-dependency', 'a', {})
    assert info.process == 'mgr-dependency'
    with pytest.raises(KeyError):
      await manager.start('nope', 'a')
    restarted = await manager.restart('mgr-dependency', 'a', actor='test')
    assert restarted.status == 'starting'
    await manager.stop('mgr-dependency', 'a')
    stopped = rt.get(Dependency, 'a')
    assert stopped is not None and stopped.status == 'stopped'


T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
T1 = datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)


def info(
  status: Status, attempt: int, started_at: datetime | None, **extra: Any
) -> TaskInfo:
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
    started_at=started_at,
    stopped_at=None,
  )
  return replace(base, **extra)


def test_attempt_tracker_follows_restart_and_recovery():
  tracker = AttemptTracker()
  steps = [
    info('starting', 0, None),
    info('running', 1, T0),
    info('stopping', 1, T0),
    # Policy restart: back to starting with attempt 1's error.
    info('starting', 1, T0, error='E: 1'),
    info('running', 2, T1),
    info('stopping', 2, T1),
    # Recovery after dependency loss: a new number while starting.
    info('starting', 3, T1, error='E: 2'),
    info('waiting', 3, T1),
    info('stopped', 3, T1, stopped_at=T1),
  ]
  records = [record for step in steps for record in tracker.update(step)]

  assert [(r.start, r.attempt, r.ended_at is not None, r.error) for r in records] == [
    (1, 1, False, None),
    (1, 1, True, 'E: 1'),
    (1, 2, False, None),
    (1, 2, True, 'E: 2'),
    (1, 3, False, None),
    (1, 3, True, None),
  ]
  assert tracker.open == {}
  assert tracker.start('p', 'i') == 1
