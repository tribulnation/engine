"""Worker processes send ('metrics', ts, rows) frames to the coordinator."""

import asyncio
import shutil
import tempfile

import pytest

from tribulnation.engine.cli.command import engine_command
from tribulnation.engine.workers import Coordinator


@pytest.mark.asyncio
async def test_worker_frames_reach_the_coordinator():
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

  frames: list[tuple[str, float, list]] = []
  try:
    async with Coordinator(1, path, command, start_timeout=30) as coordinator:
      coordinator.metrics_handlers.append(lambda *frame: frames.append(frame))
      async with asyncio.timeout(10):
        while not any(r[1] == 'proc.loop_lag' for _, _, rows in frames for r in rows):
          await asyncio.sleep(0.05)
  finally:
    shutil.rmtree(directory, ignore_errors=True)
  assert {process for process, _, _ in frames} == {'w0'}
