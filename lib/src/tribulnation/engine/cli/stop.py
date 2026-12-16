"""CLI command: ``engine stop`` — stop a detached engine process."""

import os
import signal

import typer

from .start import PIDFILE


def stop() -> None:
  """Stop a detached engine process."""
  if not PIDFILE.exists():
    typer.echo('No .engine.pid file found — is the engine running?', err=True)
    raise typer.Exit(1)

  pid = int(PIDFILE.read_text().strip())
  try:
    os.kill(pid, signal.SIGTERM)
  except ProcessLookupError:
    typer.echo(f'Process {pid} not found — removing stale pidfile.')
    PIDFILE.unlink(missing_ok=True)
    raise typer.Exit(1)

  typer.echo(f'Stopped (pid {pid}).')
