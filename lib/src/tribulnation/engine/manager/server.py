"""The manager's HTTP server: uvicorn, stopped by SIGINT/SIGTERM without killing the process.

uvicorn (0.29+) captures SIGINT/SIGTERM while serving and, once the server has shut
down, raises the captured signal again so the process gets its default behaviour. For
SIGTERM that terminates the manager right after its HTTP server stops, before the
runtime stops its tasks: no `Process.shutdown` ran, so resting orders stayed on the
venues (2026-10-14, an Aster quote left behind by an engine restart).
"""

from collections.abc import Iterator
import asyncio
import contextlib
import signal

import uvicorn

SIGNALS = (signal.SIGINT, signal.SIGTERM)


class Server(uvicorn.Server):
  """A uvicorn server whose SIGINT/SIGTERM only end `serve`, so the caller can clean up."""

  @contextlib.contextmanager
  def capture_signals(self) -> Iterator[None]:
    """Handle SIGINT/SIGTERM as uvicorn does (graceful, then forced), without raising them again afterwards."""
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []
    for sig in SIGNALS:
      try:
        loop.add_signal_handler(sig, self.handle_exit, sig, None)
        installed.append(sig)
      except (NotImplementedError, RuntimeError):
        pass
    try:
      yield
    finally:
      for sig in installed:
        loop.remove_signal_handler(sig)
