"""CLI command: `engine register`, load process classes into the running manager."""

from typing_extensions import Annotated

import httpx
import typer

ENGINE_HTTP = 'http://localhost:3121'


def register(
  target: Annotated[
    str,
    typer.Argument(
      help='Target to load: "path/to/module.py:ClassName" or "module:Class1,Class2".',
    ),
  ],
  url: Annotated[
    str, typer.Option('--url', '-u', help='Manager HTTP URL.')
  ] = ENGINE_HTTP,
):
  """Register a process class with the running manager."""
  resp = httpx.post(f'{url}/api/processes', json={'target': target})
  if resp.is_error:
    typer.echo(f'Error: {resp.text}', err=True)
    raise typer.Exit(1)
  names = [process['name'] for process in resp.json()]
  typer.echo(f'Registered {target}. Processes: {", ".join(names)}')
