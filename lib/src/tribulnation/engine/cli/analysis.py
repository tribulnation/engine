"""CLI commands: `engine check` and `engine graph`, read from the configured process classes (docs: reference/cli.md#checking-a-configuration, reference/cli.md#the-graph-json).

Both import the strategy code of `[engine] processes`, in this interpreter:
run them where the sim runs (the config's directory, with the strategy package
importable).
"""

from typing_extensions import Annotated
from pathlib import Path
import json

import typer

Config = Annotated[
  Path,
  typer.Option('--config', '-c', help='engine.toml whose processes and tasks to read.'),
]


def config_path(config: Path, /) -> Path:
  """The config, which must exist.

  Raises:
    typer.Exit: 2 if it doesn't.
  """
  if not config.is_file():
    typer.echo(f'{config}: no such config file', err=True)
    raise typer.Exit(2)
  return config


def check(config: Config = Path('engine.toml')):
  """Check every configured task, and the source of every process, against the process classes.

  Prints each finding, one line per colocation group of several processes,
  then `N processes, M tasks: ok`; exits 1 on any error.
  """
  from tribulnation.engine.analysis.check import check_config

  report = check_config(config_path(config))
  for diagnostic in report.diagnostics:
    typer.echo(str(diagnostic))
  for group in report.groups:
    if len(group) > 1:
      typer.echo(f'colocated: {", ".join(group)}')
  errors = sum(d.severity == 'error' for d in report.diagnostics)
  warnings = len(report.diagnostics) - errors
  counted = f'{len(report.processes)} processes, {report.tasks} tasks'
  if errors:
    typer.echo(f'{counted}: {errors} error(s), {warnings} warning(s)')
    raise typer.Exit(1)
  typer.echo(f'{counted}: ok' + (f', {warnings} warning(s)' if warnings else ''))


def graph(
  config: Config = Path('engine.toml'),
  output: Annotated[
    Path | None,
    typer.Option(
      '--output', '-o', help='Write the graph JSON here instead of printing it.'
    ),
  ] = None,
):
  """Print the graph JSON of the configured processes and every process they require."""
  from tribulnation.engine.analysis.check import check_config
  from tribulnation.engine.analysis.graph import process_graph

  path = config_path(config).resolve()
  report = check_config(path)
  imports = [d for d in report.diagnostics if d.code == 'C000']
  if imports:
    typer.echo(str(imports[0]), err=True)
    raise typer.Exit(1)
  text = json.dumps(process_graph(report.processes, path.parent), indent=2) + '\n'
  if output is None:
    typer.echo(text, nl=False)
  else:
    output.write_text(text)
    typer.echo(f'wrote {output}: {len(report.processes)} processes', err=True)


def schema(
  output: Annotated[
    Path | None, typer.Option('--output', '-o', help='Write it here.')
  ] = None,
):
  """Print the JSON Schema of engine.toml, with the installed SDK's accounts, for editors.

  `tn engine schema -o engine.schema.json`, then `#:schema ./engine.schema.json` as the
  first line of engine.toml (Taplo, Even Better TOML). Regenerate after upgrades.
  """
  from tribulnation.engine.analysis.schema import engine_schema

  text = json.dumps(engine_schema(), indent=2) + '\n'
  if output is None:
    typer.echo(text, nl=False)
  else:
    output.write_text(text)
