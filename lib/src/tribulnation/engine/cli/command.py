"""How the engine's own subprocesses invoke its CLI."""

import sys


def engine_command() -> list[str]:
  """The CLI under the current interpreter: `python -m tribulnation.engine.cli`.

  Subprocesses (the launcher's gateway and manager, the systemd unit, profiling)
  use it rather than `tn`, so they run the same installation without relying
  on PATH.
  """
  return [sys.executable, '-m', 'tribulnation.engine.cli']
