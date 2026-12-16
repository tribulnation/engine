"""SIGTERM during an in-flight stop of a run that ignores cancellation: the manager still exits (engine#41)."""

from importlib.util import find_spec
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.request

import pytest

from test_server import free_port, wait_listening

SCRIPT = textwrap.dedent(
  """
  import asyncio, sys
  from pathlib import Path
  from typing_extensions import Any, cast
  from tribulnation.engine.cli.manager import exit_if_stuck
  from tribulnation.engine.event_loop import loop_factory
  from tribulnation.engine.manager import Manager, Store
  from tribulnation.engine.process import BaseParams, Process, StopReason
  from tribulnation.engine.runtime import Runtime

  OUT = Path(sys.argv[1])
  PORT = int(sys.argv[2])
  LOOP = sys.argv[3]


  class Quoting(Process[BaseParams], name='quoting'):
    async def run(self):
      await asyncio.Event().wait()

    async def shutdown(self, reason: StopReason):
      OUT.write_text(f'shutdown {reason}')


  class Stubborn(Process[BaseParams], name='stubborn'):
    stop_timeout = 3.0

    async def run(self):
      while True:
        try:
          await asyncio.sleep(1)
        except asyncio.CancelledError:
          pass


  async def main():
    runtime = Runtime(cast(Any, None), waiting_timeout=1.0)
    manager = Manager(runtime, Store(OUT.parent / 'engine.db')).register(Quoting, Stubborn)
    async with manager:
      await manager.start('quoting', 'q', {})
      await manager.start('stubborn', 's', {})
      print('ready', flush=True)
      await manager.serve('127.0.0.1', PORT)
    print('manager exited', flush=True)
    exit_if_stuck(runtime)
    print('exited cleanly', flush=True)


  asyncio.run(main(), loop_factory=loop_factory(LOOP))
  """
)


@pytest.mark.parametrize(
  'loop',
  [
    'asyncio',
    pytest.param(
      'uvloop',
      marks=pytest.mark.skipif(
        find_spec('uvloop') is None, reason='uvloop not installed'
      ),
    ),
  ],
)
def test_sigterm_during_a_stuck_stop_exits_and_records_tasks(tmp_path: Path, loop: str):
  script = tmp_path / 'serve.py'
  script.write_text(SCRIPT)
  out = tmp_path / 'shutdown.txt'
  port = free_port()
  proc = subprocess.Popen(
    [sys.executable, str(script), str(out), str(port), loop],
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
  )
  try:
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == 'ready'
    wait_listening(port)
    request = urllib.request.Request(
      f'http://127.0.0.1:{port}/api/task/stubborn/s', method='DELETE'
    )
    replies: list[int] = []

    def send():
      try:
        replies.append(urllib.request.urlopen(request, timeout=30).status)
      except urllib.error.HTTPError as error:
        replies.append(error.code)

    # In flight until the run is abandoned, after `stop_timeout`.
    stop = threading.Thread(target=send, daemon=True)
    stop.start()
    time.sleep(0.5)
    started = time.monotonic()
    proc.send_signal(signal.SIGTERM)
    output, _ = proc.communicate(timeout=20)
    elapsed = time.monotonic() - started
    stop.join(timeout=5)
  finally:
    if proc.poll() is None:
      proc.kill()
  assert proc.returncode == 1, output
  assert 'manager exited' in output
  assert 'runs still running after shutdown: stubborn/s' in output
  assert 'exited cleanly' not in output
  assert elapsed < 10, output
  # The HTTP server stops waiting on the request; the stop goes on in the shutdown.
  assert replies == [500]
  assert out.read_text() == 'shutdown shutdown'
  with sqlite3.connect(tmp_path / 'engine.db') as db:
    statuses = dict(db.execute('SELECT process, status FROM tasks').fetchall())
  assert statuses == {'quoting': 'stopped', 'stubborn': 'error'}
