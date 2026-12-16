"""`tn engine start` on each `[daemon] loop`: launcher, gateway, manager and worker all run on it and stop on Ctrl-C."""

from importlib.util import find_spec
from pathlib import Path
import asyncio
import importlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

import pytest

from tribulnation.engine.cli.command import engine_command
from tribulnation.engine.event_loop import EventLoop, loop_factory

start_cli = importlib.import_module('tribulnation.engine.cli.start')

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


def free_port() -> int:
  """A TCP port nothing listens on now."""
  with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    return s.getsockname()[1]


def wait_listening(port: int, proc: subprocess.Popen[str], timeout: float = 60):
  """Wait until something listens on `port`, failing if `proc` exits first."""
  deadline = time.monotonic() + timeout
  while time.monotonic() < deadline and proc.poll() is None:
    with socket.socket() as s:
      if s.connect_ex(('127.0.0.1', port)) == 0:
        return
    time.sleep(0.05)
  raise TimeoutError(f'nothing listening on {port}')


@pytest.mark.parametrize('loop', LOOPS)
def test_every_process_runs_on_the_loop_and_stops_on_sigint(loop: str):
  directory = tempfile.mkdtemp(prefix='engine-', dir='/tmp')
  port = free_port()
  with open(f'{directory}/engine.toml', 'w') as f:
    f.write(
      f'[daemon]\nloop = "{loop}"\nworkers = 1\nport = {port}\n'
      f'socket = "{directory}/gw.sock"\ndb = "{directory}/engine.db"\n'
      '[daemon.diagnostics]\ninterval = 0\n'
    )
  proc = subprocess.Popen(
    [*engine_command(), 'start', '--host', '127.0.0.1'],
    cwd=directory,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
  )
  try:
    wait_listening(port, proc)
    proc.send_signal(signal.SIGINT)
    output, _ = proc.communicate(timeout=30)
  finally:
    if proc.poll() is None:
      proc.kill()
      proc.communicate()
    shutil.rmtree(directory, ignore_errors=True)

  assert proc.returncode == 0, output
  lines = [line for line in output.splitlines() if f'event loop: {loop}' in line]
  assert len(lines) == 4, output
  assert sum('[gateway]' in line for line in lines) == 1, output
  assert sum('[manager]' in line and ' w0 ' in line for line in lines) == 1, output
  assert 'exited with code' not in output


GATEWAY = """
import os, signal, sys, time
print('gateway', os.getpid(), os.getpgid(0), os.getsid(0), flush=True)
signal.signal(signal.SIGTERM, lambda *_: (print('gateway SIGTERM', flush=True), sys.exit(0)))
while True:
    time.sleep(1)
"""
"""A gateway stand-in: reports its group and session, and when it's stopped."""

MANAGER = """
import os, subprocess, sys
print('manager', os.getpid(), os.getpgid(0), os.getsid(0), flush=True)
subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(1); print("worker exited", flush=True)'])
sys.exit(3)
"""
"""A manager stand-in that dies at once, leaving a worker that holds its stdout for a second."""


@pytest.mark.parametrize('loop', LOOPS)
def test_launcher_children_and_stop_order_match_on_every_loop(
  loop: EventLoop,
  monkeypatch: pytest.MonkeyPatch,
  tmp_path: Path,
  capsys: pytest.CaptureFixture[str],
):
  """Children lead groups of their own in the launcher's session; the gateway outlives a dead manager's workers."""
  monkeypatch.chdir(tmp_path)

  code = asyncio.run(
    start_cli._run(
      [sys.executable, '-c', GATEWAY],
      [sys.executable, '-c', MANAGER],
      shutdown_timeout=10,
    ),
    loop_factory=loop_factory(loop),
  )

  output = [line.split(' ', 1)[1] for line in capsys.readouterr().out.splitlines()]
  assert code == 3, output
  assert output.index('worker exited') < output.index('gateway SIGTERM'), output
  for name in ('gateway', 'manager'):
    (line,) = [
      line for line in output if line.startswith(f'{name} ') and 'SIG' not in line
    ]
    pid, pgid, sid = map(int, line.split()[1:])
    assert (pgid, sid) == (pid, os.getsid(0)), line
