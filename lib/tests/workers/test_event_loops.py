"""The coordinator and its workers on each `[daemon] loop`: start, IPC across workers, stop."""

from importlib.util import find_spec
import asyncio
import os
import shutil
import tempfile

import pytest

from tribulnation.engine.cli.command import engine_command
from tribulnation.engine.event_loop import EventLoop, loop_factory
from tribulnation.engine.runtime import LogEntry
from tribulnation.engine.workers import Coordinator

from procs import Far, Source
from test_coordinator import status, until, value

LOOPS = [
  'asyncio',
  pytest.param(
    'uvloop',
    marks=pytest.mark.skipif(
      find_spec('uvloop') is None, reason='uvloop not installed'
    ),
  ),
]
"""Every event loop, uvloop's skipped without it."""


@pytest.mark.parametrize('loop', LOOPS)
def test_workers_run_and_stop_on_the_configured_loop(loop: EventLoop):
  """The coordinator runs on `loop` as the manager would, and its workers read it from the config."""
  directory = tempfile.mkdtemp(prefix='engine-', dir='/tmp')
  path = f'{directory}/c.sock'
  config = f'{directory}/engine.toml'
  with open(config, 'w') as f:
    f.write(f'[daemon]\nloop = "{loop}"\ndb = "{directory}/engine.db"\n')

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

  entries: list[LogEntry] = []

  async def main():
    async with Coordinator(2, path, command, start_timeout=30) as engine:
      engine.events.log_handlers.append(entries.append)
      await engine.start(Source, 'shared', worker=0)
      await engine.start(Far, 'x', worker=1)
      await until(lambda: value(engine, 'far', 'x', 'ticks'))
      seen = {
        'coordinator': type(asyncio.get_running_loop()).__module__.partition('.')[0],
        'worker': value(engine, 'far', 'x', 'loop'),
        'ticks': value(engine, 'far', 'x', 'ticks'),
      }
      processes = [slot.process for slot in engine.pool.slots.values()]
      groups = [
        (os.getpgid(p.pid), os.getsid(p.pid)) for p in processes if p is not None
      ]
    return engine, seen, processes, groups

  try:
    engine, seen, processes, groups = asyncio.run(
      main(), loop_factory=loop_factory(loop)
    )
  finally:
    shutil.rmtree(directory, ignore_errors=True)

  assert seen == {'coordinator': loop, 'worker': loop, 'ticks': [0, 1, 2]}
  assert status(engine, 'far', 'x') == 'stopped'
  assert status(engine, 'source', 'shared') == 'stopped'
  assert any(e.msg == 'cleanup shutdown' for e in entries)
  assert all(p is not None and p.returncode == 0 for p in processes)
  # Each worker leads a group of its own, in this session (not `setsid`).
  assert groups == [(p.pid, os.getsid(0)) for p in processes if p is not None]
  assert not os.path.exists(path)
