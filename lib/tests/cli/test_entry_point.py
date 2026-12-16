"""The engine registers its command tree as a `tn` plugin, and nothing else."""

from importlib.metadata import entry_points
import subprocess

import typer

from tribulnation.engine.cli import app
from tribulnation.engine.cli.command import engine_command


def test_tn_entry_point_resolves_to_engine_typer_app():
  """`tn engine` loads the engine's Typer app."""
  (ep,) = [
    ep for ep in entry_points(group='tribulnation.commands') if ep.name == 'engine'
  ]
  loaded = ep.load()
  assert isinstance(loaded, typer.Typer)
  assert loaded is app


def test_no_engine_console_script():
  """`tn engine` is the only entry point; there is no `engine` alias."""
  assert not [ep for ep in entry_points(group='console_scripts') if ep.name == 'engine']


def test_engine_command_runs_the_cli():
  """Subprocesses run the CLI with `python -m tribulnation.engine.cli`."""
  result = subprocess.run(
    [*engine_command(), '--help'], capture_output=True, text=True, timeout=60
  )
  assert result.returncode == 0
  assert 'tn engine' in result.stdout
