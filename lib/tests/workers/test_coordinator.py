"""A coordinator with real worker processes: placement, IPC, loss, stops and worker exits (docs: internals/workers.md#starting-across-workers)."""

from typing_extensions import Any, AsyncIterator, Callable
import asyncio
import os
import shutil
import signal
import sys
import tempfile

import pydantic
import pytest
import pytest_asyncio

from tribulnation.engine.cli.command import engine_command
from tribulnation.engine.process import PlacementConflict, TaskIdMismatch, TaskInfo
from tribulnation.engine.runtime import Key, LogEntry, StreamUpdate
from tribulnation.engine.workers import Coordinator

from procs import Announcer, Beside, Far, Follower, Keyed, Near, Source, Spawner

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[Coordinator]:
  """A coordinator of two workers without a gateway, with short timeouts."""
  directory = tempfile.mkdtemp(prefix='engine-', dir='/tmp')
  path = f'{directory}/c.sock'
  config = f'{directory}/engine.toml'
  with open(config, 'w') as f:
    f.write(f'[daemon]\ndb = "{directory}/engine.db"\n')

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

  try:
    async with Coordinator(
      2, path, command, waiting_timeout=5, auto_stop_grace=0.2, start_timeout=30
    ) as coordinator:
      yield coordinator
  finally:
    shutil.rmtree(directory, ignore_errors=True)


async def until(condition: Callable[[], bool], timeout: float = 10):
  """Wait until a condition holds."""
  async with asyncio.timeout(timeout):
    while not condition():
      await asyncio.sleep(0.01)


def states(engine: Coordinator) -> dict[str, Any]:
  """Every task's status and dashboard States, to show when a wait fails."""
  return {
    f'{key.process}/{key.id}': (
      task.status,
      task.worker,
      task.attempts,
      {n: c.value for n, c in (task.attempt.cells.items() if task.attempt else ())},
    )
    for key, task in engine.tasks.items()
  }


def value(engine: Coordinator, process: str, id: str, name: str) -> Any:
  """A dashboard State's latest value, as the worker reported it; `None` before it did."""
  task = engine.tasks.get(Key(process, id))
  attempt = None if task is None else task.attempt
  cell = None if attempt is None else attempt.cells.get(name)
  return None if cell is None else cell.value


def status(engine: Coordinator, process: str, id: str) -> str | None:
  task = engine.tasks.get(Key(process, id))
  return None if task is None else task.status


def logs(engine: Coordinator) -> list[LogEntry]:
  entries: list[LogEntry] = []
  engine.events.log_handlers.append(entries.append)
  return entries


async def test_colocated_requirements_run_on_one_worker(engine: Coordinator):
  await engine.start(Near, 'a')
  await until(lambda: value(engine, 'near', 'a', 'source_pid'))

  assert (
    engine.tasks[Key('near', 'a')].worker == engine.tasks[Key('source', 'a')].worker
  )
  assert value(engine, 'near', 'a', 'source_pid') == value(engine, 'near', 'a', 'pid')


async def test_rpc_state_and_streams_across_workers(engine: Coordinator):
  await engine.start(Source, 'shared', worker=0)
  await engine.start(Far, 'x', worker=1)
  await until(lambda: value(engine, 'far', 'x', 'ticks'))

  assert value(engine, 'far', 'x', 'source_pid') != value(engine, 'far', 'x', 'pid')
  assert value(engine, 'far', 'x', 'doubled') == 6.0
  assert value(engine, 'far', 'x', 'error') == 'boom'
  assert value(engine, 'far', 'x', 'ticks') == [0, 1, 2]


async def test_dependency_loss_and_recovery_across_workers(engine: Coordinator):
  entries = logs(engine)
  await engine.start(Source, 'shared', worker=0)
  await engine.start(Far, 'x', worker=1)
  await until(lambda: value(engine, 'far', 'x', 'ticks'))

  await engine.restart(Source, 'shared')

  await until(
    lambda: (
      engine.tasks[Key('far', 'x')].attempts == 2 and value(engine, 'far', 'x', 'ticks')
    )
  )
  far = [e.msg for e in entries if e.process == 'far']
  assert 'dependency lost: source (source/shared)' in far
  assert 'cleanup dependency' in far
  assert engine.tasks[Key('source', 'shared')].worker == 0


async def test_restart_with_invalid_params_leaves_the_task_running(
  engine: Coordinator,
):
  await engine.start(Source, 'a')
  await until(lambda: value(engine, 'source', 'a', 'ready'))
  with pytest.raises(pydantic.ValidationError):
    await engine.restart(Source, 'a', {'unknown': 1})
  task = engine.tasks[Key('source', 'a')]
  assert task.status == 'running' and task.attempts == 1


async def test_restart_under_another_id_leaves_the_task_running(
  engine: Coordinator,
):
  await engine.start(Keyed, 'a')
  await until(lambda: status(engine, 'keyed', 'a') == 'running')
  with pytest.raises(TaskIdMismatch):
    await engine.restart(Keyed, 'a', {'market': 'b'})
  task = engine.tasks[Key('keyed', 'a')]
  assert task.status == 'running' and task.attempts == 1


async def test_optional_requirement_follows_restarts_across_workers(
  engine: Coordinator,
):
  entries = logs(engine)
  await engine.start(Source, 'shared', worker=0)
  await engine.start(Follower, 'f', worker=1)
  await until(
    lambda: (value(engine, 'follower', 'f', 'seen') or [])[-1:] == ['available']
  )
  await engine.start(Far, 'x', worker=1)
  await until(lambda: value(engine, 'follower', 'f', 'prices') == [0.0, 3.0])

  await engine.restart(Source, 'shared')

  # The watch fails with the old attempt and starts again on the new one, which
  # Far sets to 3.0 again once it recovers, maybe before the watch is back.
  try:
    await until(
      lambda: (
        len(value(engine, 'follower', 'f', 'prices')) > 2
        and value(engine, 'follower', 'f', 'prices')[-1] == 3.0
      )
    )
  except TimeoutError:
    pytest.fail(f'{states(engine)}')
  follower = [e.msg for e in entries if e.process == 'follower']
  assert follower[-2:] == [
    'optional dependency unavailable: source (source/shared)',
    'optional dependency available: source (source/shared)',
  ]
  assert status(engine, 'follower', 'f') == 'running'
  assert engine.tasks[Key('follower', 'f')].attempts == 1


async def test_requirement_binds_on_another_worker_after_its_key_ran_here(
  engine: Coordinator,
):
  # A requirement target auto-started and
  # auto-stopped on one worker, then auto-started on another for a dependent on
  # the first. The ballast makes worker 1 the least loaded for the first start.
  await engine.start(Source, 'ballast', worker=0)
  await engine.start(Far, 'a', worker=1)
  await until(lambda: status(engine, 'far', 'a') == 'running')
  assert engine.tasks[Key('source', 'shared')].worker == 1
  await engine.stop(Far, 'a')
  await until(lambda: status(engine, 'source', 'shared') == 'stopped')
  await engine.stop(Source, 'ballast')

  await engine.start(Far, 'b', worker=1)

  assert engine.tasks[Key('source', 'shared')].worker == 0
  try:
    await until(lambda: value(engine, 'far', 'b', 'ticks'))
  except TimeoutError:
    pytest.fail(f'{states(engine)}')
  assert value(engine, 'far', 'b', 'source_pid') != value(engine, 'far', 'b', 'pid')
  assert engine.tasks[Key('far', 'b')].attempts == 1


async def test_explicit_stop_stops_dependents_on_other_workers_first(
  engine: Coordinator,
):
  entries = logs(engine)
  await engine.start(Source, 'shared', worker=0)
  await engine.start(Far, 'x', worker=1)
  await until(lambda: status(engine, 'far', 'x') == 'running')

  await engine.stop(Source, 'shared')

  assert status(engine, 'far', 'x') == 'stopped'
  assert status(engine, 'source', 'shared') == 'stopped'
  messages = [e.msg for e in entries]
  assert messages.index('stop far/x by api (requires source/shared)') < messages.index(
    'cleanup requested'
  )


async def test_unneeded_auto_started_task_stops_once_its_dependent_stops(
  engine: Coordinator,
):
  await engine.start(Far, 'x', worker=1)
  await until(lambda: status(engine, 'source', 'shared') == 'running')

  await engine.stop(Far, 'x')

  await until(lambda: status(engine, 'source', 'shared') == 'stopped')


async def test_worker_exit_fails_its_tasks_and_dependents_recover(engine: Coordinator):
  changes: list[TaskInfo] = []
  engine.events.change_handlers.append(changes.append)
  await engine.start(Source, 'shared', worker=0)
  await engine.start(Far, 'x', worker=1)
  await until(lambda: value(engine, 'far', 'x', 'ticks'))
  process = engine.pool.slots[0].process
  assert process is not None

  os.kill(process.pid, signal.SIGKILL)

  # Far recovers: its next attempt auto-starts the source on the surviving worker.
  await until(
    lambda: (
      engine.tasks[Key('far', 'x')].attempts == 2
      and status(engine, 'far', 'x') == 'running'
    )
  )
  errors = [c for c in changes if c.process == 'source' and c.status == 'error']
  assert len(errors) == 1
  assert (errors[0].error or '').startswith('ConnectionLost: worker 0 exited with code')
  assert engine.tasks[Key('source', 'shared')].worker == 1
  await until(lambda: engine.pool.slots[0].ready)
  assert engine.pool.slots[0].incarnation == 2


async def test_control_plane_from_a_task_on_a_worker(engine: Coordinator):
  await engine.start(Spawner, 's')

  await until(lambda: value(engine, 'spawner', 's', 'started') == 'starting')
  await until(lambda: status(engine, 'source', 'spawned') == 'running')
  assert engine.tasks[Key('source', 'spawned')].explicit


async def test_start_refused_when_colocated_tasks_run_elsewhere(engine: Coordinator):
  await engine.start(Near, 'a', worker=0)

  # source/a can't move: near/a requires it.
  with pytest.raises(PlacementConflict):
    await engine.start(Beside, 'a', worker=1)

  assert Key('beside', 'a') not in engine.tasks
  assert engine.tasks[Key('source', 'a')].worker == 0


async def test_a_task_nothing_requires_moves_to_join_its_group(engine: Coordinator):
  entries = logs(engine)
  await engine.start(Source, 'a', worker=0)
  await until(lambda: status(engine, 'source', 'a') == 'running')

  await engine.start(Near, 'a', worker=1)

  await until(lambda: value(engine, 'near', 'a', 'source_pid'))
  assert engine.tasks[Key('source', 'a')].worker == 1
  assert engine.tasks[Key('source', 'a')].explicit
  assert value(engine, 'near', 'a', 'source_pid') == value(engine, 'near', 'a', 'pid')
  assert 'restart source/a by near/a' in [e.msg for e in entries]


async def test_logs_and_dashboard_states_reach_the_coordinator(engine: Coordinator):
  entries = logs(engine)
  await engine.start(Far, 'x')
  await until(lambda: value(engine, 'far', 'x', 'doubled') == 6.0)

  await engine.stop(Far, 'x')

  assert any(
    e.process == 'far' and e.msg == 'cleanup requested' and e.attempt == 1
    for e in entries
  )


async def test_ui_stream_events_reach_the_coordinator_in_order(engine: Coordinator):
  updates: list[StreamUpdate] = []
  engine.events.stream_handlers.append(updates.append)
  await engine.start(Announcer, 'x')
  await until(lambda: len(updates) == 4)

  assert [(u.process, u.id, u.attempt, u.name) for u in updates] == [
    ('announcer', 'x', 1, 'fills')
  ] * 4
  assert [u.event for u in updates[:3]] == [0, 1, 2]
  assert isinstance(updates[3].event, str) and 'lambda' in updates[3].event


async def test_shutdown_stops_every_task_then_the_workers():
  directory = tempfile.mkdtemp(prefix='engine-', dir='/tmp')
  path = f'{directory}/c.sock'
  config = f'{directory}/engine.toml'
  with open(config, 'w') as f:
    f.write(f'[daemon]\ndb = "{directory}/engine.db"\n')

  def command(index: int, incarnation: int) -> list[str]:
    return [
      *engine_command(),
      'worker',
      '--index',
      str(index),
      '--coordinator',
      path,
      '--incarnation',
      str(incarnation),
      '--socket',
      '',
      '--config',
      config,
    ]

  entries: list[LogEntry] = []
  try:
    async with Coordinator(2, path, command) as engine:
      engine.events.log_handlers.append(entries.append)
      await engine.start(Source, 'shared', worker=0)
      await engine.start(Far, 'x', worker=1)
      await until(lambda: status(engine, 'far', 'x') == 'running')
      processes = [slot.process for slot in engine.pool.slots.values()]
  finally:
    shutil.rmtree(directory, ignore_errors=True)

  assert status(engine, 'far', 'x') == 'stopped'
  assert status(engine, 'source', 'shared') == 'stopped'
  assert any(e.msg == 'cleanup shutdown' for e in entries)
  assert all(p is not None and p.returncode == 0 for p in processes)
  assert not os.path.exists(path)
  assert sys.modules['procs'].Source is Source


async def test_a_worker_that_cannot_start_fails_the_start():
  directory = tempfile.mkdtemp(prefix='engine-', dir='/tmp')

  def command(index: int, incarnation: int) -> list[str]:
    return [sys.executable, '-c', 'raise SystemExit(3)']

  try:
    with pytest.raises(RuntimeError, match='exited with code 3 while starting'):
      async with Coordinator(2, f'{directory}/c.sock', command, start_timeout=30):
        pass
  finally:
    shutil.rmtree(directory, ignore_errors=True)
