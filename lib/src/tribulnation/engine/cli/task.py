"""CLI commands: `engine task ...`, control actions attributed to `cli`."""

from collections.abc import Awaitable, Callable
from typing_extensions import TYPE_CHECKING, Annotated
import asyncio
import json

import typer

if TYPE_CHECKING:
  from tribulnation.engine.client import TaskClient

ENGINE_HTTP = 'http://localhost:3121'

task_app = typer.Typer(name='task')

Url = Annotated[str, typer.Option('--url', '-u', help='Engine HTTP URL.')]
ProcessArg = Annotated[str, typer.Argument(help='Process name.')]
IdArg = Annotated[str, typer.Argument(help='Task ID.')]
ParamOpt = Annotated[
  list[str] | None,
  typer.Option(
    '--param', '-p', '--arg', '-a', help='Task param as key=value (repeatable).'
  ),
]


@task_app.command('list')
def task_list(url: Url = ENGINE_HTTP):
  """List active tasks."""
  run(url, lambda client: client.list())


@task_app.command('get')
def task_get(process: ProcessArg, id: IdArg, url: Url = ENGINE_HTTP):
  """Get a task's status."""
  run(url, lambda client: client.get(process, id))


@task_app.command('start')
def task_start(
  process: ProcessArg, id: IdArg, param: ParamOpt = None, url: Url = ENGINE_HTTP
):
  """Start a task."""
  params = parse_params(param or [])
  run(url, lambda client: client.start(process, id, params))


@task_app.command('restart')
def task_restart(
  process: ProcessArg, id: IdArg, param: ParamOpt = None, url: Url = ENGINE_HTTP
):
  """Restart a task, with new params or its current ones."""
  params = parse_params(param) if param else None
  run(url, lambda client: client.restart(process, id, params))


@task_app.command('stop')
def task_stop(process: ProcessArg, id: IdArg, url: Url = ENGINE_HTTP):
  """Stop a task and wait for its cleanup."""
  run(url, lambda client: client.stop(process, id))
  typer.echo('Stopped.')


def parse_params(pairs: list[str]) -> dict[str, str]:
  """`key=value` pairs as raw params; the engine validates and coerces them."""
  params: dict[str, str] = {}
  for pair in pairs:
    key, sep, value = pair.partition('=')
    if not sep:
      raise typer.BadParameter(
        f'expected key=value, got {pair!r}', param_hint='--param'
      )
    params[key] = value
  return params


def run(url: str, action: 'Callable[[TaskClient], Awaitable[object]]'):
  """Run one client call as `cli`, printing its JSON result or the HTTP error."""
  import httpx
  from pydantic_core import to_jsonable_python
  from typed_core import HttpClient, NetworkError

  from tribulnation.engine.client import TaskClient

  async def call() -> object:
    """Open the client and run the action."""
    async with TaskClient(url, HttpClient(), actor='cli') as client:
      return await action(client)

  try:
    result = asyncio.run(call())
  except httpx.HTTPStatusError as exc:
    typer.echo(f'Error {exc.response.status_code}: {exc.response.text}', err=True)
    raise typer.Exit(1) from exc
  except NetworkError as exc:
    typer.echo(f'Error: {exc}', err=True)
    raise typer.Exit(1) from exc
  if result is not None:
    typer.echo(json.dumps(to_jsonable_python(result), indent=2))
