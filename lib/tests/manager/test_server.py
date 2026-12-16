"""Manager HTTP server: SIGTERM ends `serve`, and every task still runs its `shutdown`."""

from pathlib import Path
import signal
import socket
import subprocess
import sys
import textwrap
import time

SCRIPT = textwrap.dedent(
  """
  import asyncio, sys
  from pathlib import Path
  from typing_extensions import Any, cast
  from tribulnation.engine.manager import Manager, Store
  from tribulnation.engine.process import BaseParams, Process, StopReason
  from tribulnation.engine.runtime import Runtime

  OUT = Path(sys.argv[1])
  PORT = int(sys.argv[2])


  class Quoting(Process[BaseParams], name='quoting'):
    async def run(self):
      await asyncio.Event().wait()

    async def shutdown(self, reason: StopReason):
      OUT.write_text(f'shutdown {reason}')


  async def main():
    runtime = Runtime(cast(Any, None), waiting_timeout=1.0)
    manager = Manager(runtime, Store(OUT.parent / 'engine.db')).register(Quoting)
    async with manager:
      await manager.start('quoting', 'q', {})
      print('ready', flush=True)
      await manager.serve('127.0.0.1', PORT)
    print('exited cleanly', flush=True)


  asyncio.run(main())
  """
)


def free_port() -> int:
  with socket.socket() as s:
    s.bind(('127.0.0.1', 0))
    return s.getsockname()[1]


def wait_listening(port: int, timeout: float = 10):
  deadline = time.monotonic() + timeout
  while time.monotonic() < deadline:
    with socket.socket() as s:
      if s.connect_ex(('127.0.0.1', port)) == 0:
        return
    time.sleep(0.05)
  raise TimeoutError(f'nothing listening on {port}')


def test_sigterm_stops_tasks_through_shutdown(tmp_path: Path):
  script = tmp_path / 'serve.py'
  script.write_text(SCRIPT)
  out = tmp_path / 'shutdown.txt'
  port = free_port()
  proc = subprocess.Popen(
    [sys.executable, str(script), str(out), str(port)],
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
  )
  try:
    assert proc.stdout is not None
    assert proc.stdout.readline().strip() == 'ready'
    wait_listening(port)
    proc.send_signal(signal.SIGTERM)
    output, _ = proc.communicate(timeout=15)
  finally:
    if proc.poll() is None:
      proc.kill()
  assert proc.returncode == 0, output
  assert 'exited cleanly' in output
  assert out.read_text().startswith('shutdown')
