"""CLI commands: `engine stack ...`, plan-then-confirm writes attributed to `cli`
(docs: reference/cli.md#stacks).

Stack files hold a plain stack's `tasks` or a class stack's `kind` and
`params`; `check` expands a class stack offline, with no engine running.
"""

from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing_extensions import TYPE_CHECKING, Annotated, Any, Literal
import asyncio
import json
import os
import tomllib

import typer

from .analysis import Config, config_path
from .task import ENGINE_HTTP, Url

if TYPE_CHECKING:
  from tribulnation.engine.client import StackClient
  from tribulnation.engine.manager.stack_wire import (
    BatchResponse,
    PlanResponse,
    StackKind,
  )
  from tribulnation.engine.stacks.kinds import Stack
  from tribulnation.engine.stacks.model import Finding, Plan, StackSpec

stack_app = typer.Typer(name='stack')

NameArg = Annotated[
  str,
  typer.Argument(
    help='Stack name, or a path to a stack file (./btc.toml) to take it from.',
    callback=lambda value: stack_name(value),
  ),
]
FileArg = Annotated[
  Path,
  typer.Argument(
    help='Stack file, JSON or TOML (.toml): name, owner, labels, description, '
    'and tasks as [{process, id, params}], or a kind and its params.',
    exists=True,
    dir_okay=False,
  ),
]
NameOpt = Annotated[
  str | None, typer.Option('--name', '-n', help="Stack name; overrides the file's.")
]
OptNameArg = Annotated[
  str | None,
  typer.Argument(
    help='Stack name, or a stack file (.toml, .json) to take it from.',
    callback=lambda value: value and stack_name(value),
  ),
]
AllOpt = Annotated[
  bool, typer.Option('--all', help='Every stack at once, one confirm.')
]
YesOpt = Annotated[bool, typer.Option('--yes', '-y', help='Confirm without asking.')]
JsonOpt = Annotated[bool, typer.Option('--json', help='Print raw JSON.')]
ActorOpt = Annotated[str, typer.Option('--actor', help='Who is acting, for the audit.')]


@stack_app.command('list')
def stack_list(url: Url = ENGINE_HTTP, as_json: JsonOpt = False):
  """List stacks with their status."""
  states = run(url, 'cli', lambda client: client.list())
  if as_json:
    echo_json(states)
  else:
    for state in states:
      drift = f'  drift: {len(state.drift)}' if state.drift else ''
      reason = f'  ({state.reason})' if state.reason else ''
      kind = f'  kind: {state.spec.kind}' if state.spec.kind else ''
      typer.echo(
        f'{state.spec.name:<24} {state.status:<9} {len(state.spec.tasks)} tasks'
        f'{kind}{drift}{reason}'
      )


@stack_app.command('show')
def stack_show(name: NameArg, url: Url = ENGINE_HTTP):
  """Show a stack: kind and params, desired tasks, status, drift and live tasks, as JSON."""
  echo_json(run(url, 'cli', lambda client: client.get(name)))


@stack_app.command('audit')
def stack_audit(name: NameArg, limit: int = 20, url: Url = ENGINE_HTTP):
  """Show a stack's newest audit entries, as JSON."""
  echo_json(run(url, 'cli', lambda client: client.audit(name, limit=limit)))


@stack_app.command('kinds')
def stack_kinds(url: Url = ENGINE_HTTP, as_json: JsonOpt = False):
  """List the engine's stack kinds: name, summary and params."""
  kinds: list[StackKind] = run(url, 'cli', lambda client: client.kinds())
  if as_json:
    echo_json(kinds)
    return
  if not kinds:
    typer.echo('no stack kinds registered')
  for kind in kinds:
    summary = (kind['doc'] or '').strip().split('\n')[0]
    typer.echo(f'{kind["kind"]:<24} {summary}'.rstrip())
    for line in schema_fields(kind['schema']):
      typer.echo(f'  {line}')


@stack_app.command('check')
def stack_check(
  file: FileArg,
  name: NameOpt = None,
  config: Config = Path('engine.toml'),
  as_json: JsonOpt = False,
):
  """Expand a class stack file offline: validate its params with the kind from
  the config's `[engine] stacks`, run `check()` and print the findings and the
  tasks; exit 1 on errors. Nothing is sent to the engine."""
  from tribulnation.engine.stacks.checks import Findings
  from tribulnation.engine.stacks.kinds import expand

  spec = load_spec(file, name)
  if spec.kind is None:
    raise typer.BadParameter(
      'not a class stack: the file has no kind; plain stacks are checked by '
      '`tn engine stack plan`',
      param_hint='file',
    )
  kinds = load_kinds(config_path(config))
  findings = Findings()
  tasks = expand(spec, findings, kinds=kinds)
  if as_json:
    echo_json({
      'errors': findings.errors,
      'warnings': findings.warnings,
      'tasks': tasks,
    })
  else:
    for task in tasks or ():
      typer.echo(f'  {task.key} {json.dumps(task.params, sort_keys=True)}')
    show_findings(findings.errors, findings.warnings)
    count = f'{len(tasks)} tasks' if tasks is not None else 'not expanded'
    typer.echo(
      f'{spec.name} ({spec.kind}): {count}, {len(findings.errors)} errors, '
      f'{len(findings.warnings)} warnings'
    )
  if findings.errors:
    raise typer.Exit(1)


@stack_app.command('plan')
def stack_plan(
  file: FileArg,
  name: NameOpt = None,
  url: Url = ENGINE_HTTP,
  as_json: JsonOpt = False,
  actor: ActorOpt = 'cli',
):
  """Show what applying a stack file would do; changes nothing."""
  spec = load_spec(file, name)
  response = run(url, actor, lambda client: client.put(spec))
  show(response, as_json=as_json)
  if response['plan'].blocked:
    raise typer.Exit(1)


@stack_app.command('apply')
def stack_apply(
  file: FileArg,
  name: NameOpt = None,
  yes: YesOpt = False,
  url: Url = ENGINE_HTTP,
  as_json: JsonOpt = False,
  actor: ActorOpt = 'cli',
):
  """Plan a stack file, confirm, and apply exactly that plan."""
  spec = load_spec(file, name)
  confirmed(
    url,
    actor,
    lambda client, token: client.put(spec, confirm=token),
    yes=yes,
    as_json=as_json,
  )


@stack_app.command('pause')
def stack_pause(
  name: OptNameArg = None,
  every: AllOpt = False,
  yes: YesOpt = False,
  url: Url = ENGINE_HTTP,
  as_json: JsonOpt = False,
  actor: ActorOpt = 'cli',
):
  """Plan pausing a stack (stop every task of it, dependents first), confirm, and do it.

  With --all, every stack that isn't paused: the emergency stop."""
  one_or_all(name, every)
  if name is None:
    return confirmed_all(url, actor, 'pause', yes=yes, as_json=as_json)
  confirmed(
    url,
    actor,
    lambda client, token: client.pause(name, confirm=token),
    yes=yes,
    as_json=as_json,
  )


@stack_app.command('resume')
def stack_resume(
  name: OptNameArg = None,
  every: AllOpt = False,
  yes: YesOpt = False,
  url: Url = ENGINE_HTTP,
  as_json: JsonOpt = False,
  actor: ActorOpt = 'cli',
):
  """Plan re-applying a stack (a class stack is expanded again), confirm, and apply it.

  With --all, the stacks `pause --all` paused, and nothing paused since by hand."""
  one_or_all(name, every)
  if name is None:
    return confirmed_all(url, actor, 'resume', yes=yes, as_json=as_json)
  confirmed(
    url,
    actor,
    lambda client, token: client.resume(name, confirm=token),
    yes=yes,
    as_json=as_json,
  )


@stack_app.command('delete')
def stack_delete(
  name: NameArg,
  release: Annotated[
    bool, typer.Option('--release', help='Leave its tasks running, unmanaged.')
  ] = False,
  yes: YesOpt = False,
  url: Url = ENGINE_HTTP,
  as_json: JsonOpt = False,
  actor: ActorOpt = 'cli',
):
  """Plan removing a stack (stopping its tasks, dependents first), confirm, and do it."""
  confirmed(
    url,
    actor,
    lambda client, token: client.delete(name, confirm=token, release=release),
    yes=yes,
    as_json=as_json,
  )


def confirmed(
  url: str,
  actor: str,
  write: 'Callable[[StackClient, str | None], Awaitable[PlanResponse]]',
  *,
  yes: bool,
  as_json: bool,
):
  """Plan, show it, ask, and apply with its token; exit 1 if blocked, refused or failed."""

  async def plan_then_apply(client: 'StackClient') -> 'PlanResponse':
    """Plan, show it, ask, and apply it, on one client (one version check)."""
    response = await write(client, None)
    plan = response['plan']
    show(response, as_json=as_json)
    if plan.blocked:
      typer.echo('Blocked: fix the errors above and plan again.', err=True)
      raise typer.Exit(1)
    if not yes and not typer.confirm('Apply this plan?'):
      raise typer.Exit(1)
    return await write(client, plan.token)

  applied: PlanResponse = run(url, actor, plan_then_apply)
  result = applied.get('result')
  if as_json:
    echo_json(applied)
  elif result is not None:
    for step in result.steps:
      error = f': {step.error}' if step.error else ''
      typer.echo(f'  {step.outcome:<8} {step.action:<9} {step.key}{error}')
    typer.echo('Applied.' if result.ok else f'Failed: {result.reason}')
  if result is None or not result.ok:
    raise typer.Exit(1)


def one_or_all(name: str | None, every: bool, /):
  """Check that exactly one of a stack name and --all is given."""
  if (name is None) != every:
    raise typer.BadParameter('give a stack name or --all (not both)')


def confirmed_all(
  url: str, actor: str, action: Literal['pause', 'resume'], *, yes: bool, as_json: bool
):
  """Plan `pause --all` or `resume --all`, show each stack's plan, ask once,
  apply, and print what each stack did; exit 1 if any failed."""

  async def plan_then_apply(client: 'StackClient') -> 'BatchResponse | None':
    """Plan, show it, ask, and apply it, on one client (one version check)."""
    batch = await (client.pause_all() if action == 'pause' else client.resume_all())
    if as_json:
      echo_json(batch)
    else:
      for plan in batch['plans']:
        show_plan(plan)
    if not batch['plans']:
      typer.echo(f'Nothing to {action}.')
      return None
    if not yes and not typer.confirm(
      f'{action.capitalize()} these {len(batch["plans"])} stacks?'
    ):
      raise typer.Exit(1)
    return await client.apply_all(batch)

  done: BatchResponse | None = run(url, actor, plan_then_apply)
  results = {} if done is None else done.get('results', {})
  if as_json and done is not None:
    echo_json(done)
  elif not as_json:
    for stack, result in results.items():
      reason = f': {result.reason}' if result.reason else ''
      typer.echo(f'  {"ok" if result.ok else "FAILED":<7} {stack}{reason}')
      for step in result.steps:
        error = f': {step.error}' if step.error else ''
        typer.echo(f'    {step.outcome:<8} {step.action:<9} {step.key}{error}')
  if not all(result.ok for result in results.values()):
    raise typer.Exit(1)


def show(response: 'PlanResponse', *, as_json: bool):
  """Print a plan, readable or as JSON."""
  if as_json:
    echo_json(response)
  else:
    show_plan(response['plan'])


def show_plan(plan: 'Plan'):
  """Print a plan's steps, then its errors and warnings."""
  title = 'Delete' if plan.delete else 'Pause' if plan.pause else 'Plan for'
  typer.echo(f'{title} stack {plan.stack} (token {plan.token})')
  if not plan.steps:
    typer.echo('  no steps')
  for step in plan.steps:
    layer = '' if step.action == 'stop' else f' [layer {step.layer}]'
    note = ' (adopt)' if step.adopt else ''
    typer.echo(f'  {step.action:<9} {step.key}{layer}{note}')
    for field, change in step.diff.items():
      typer.echo(f'      {field}: {change.before!r} -> {change.after!r}')
    if step.disrupts:
      typer.echo(f'      disrupts: {", ".join(step.disrupts)}')
  show_findings(plan.errors, plan.warnings)


def show_findings(errors: 'Sequence[Finding]', warnings: 'Sequence[Finding]'):
  """Print errors, with each params error's location, then warnings."""
  for finding in errors:
    typer.echo(f'  ERROR {finding.id}: {finding.message}')
    sub_errors = finding.data.get('errors')
    for error in sub_errors if isinstance(sub_errors, list) else ():
      if isinstance(error, dict):
        loc = '.'.join(str(part) for part in error.get('loc', ()))
        typer.echo(f'      {loc}: {error.get("msg")}')
  for finding in warnings:
    typer.echo(f'  WARN  {finding.id}: {finding.message}')


def schema_fields(schema: dict[str, Any], /) -> list[str]:
  """A params schema's top-level fields: `name: type`, with `= default` or `(required)`."""
  required = set(schema.get('required', ()))
  lines: list[str] = []
  for field, prop in schema.get('properties', {}).items():
    if field in required:
      tail = ' (required)'
    elif 'default' in prop:
      tail = f' = {json.dumps(prop["default"])}'
    else:
      tail = ''
    lines.append(f'{field}: {schema_type(prop)}{tail}')
  return lines


def schema_type(schema: dict[str, Any], /) -> str:
  """A JSON schema's type, briefly: `integer`, `list[string]`, `Maker`, `string | null`."""
  if ref := schema.get('$ref'):
    return str(ref).rsplit('/', 1)[-1]
  if options := schema.get('anyOf') or schema.get('oneOf'):
    return ' | '.join(schema_type(option) for option in options)
  if 'enum' in schema:
    return ' | '.join(json.dumps(value) for value in schema['enum'])
  if 'const' in schema:
    return json.dumps(schema['const'])
  kind = schema.get('type', 'any')
  if kind == 'array':
    return f'list[{schema_type(schema.get("items", {}))}]'
  if kind == 'object' and isinstance(
    values := schema.get('additionalProperties'), dict
  ):
    return f'dict[string, {schema_type(values)}]'
  return str(kind)


def stack_name(value: str, /) -> str:
  """A stack name, or the name in the stack file (`.toml`, `.json`) at that path.

  Only a value with a path separator (`./btc.toml`, `stacks/btc.toml`) is read as
  a file: a bare value such as `prod.json` is a stack name, even if a file has it.
  """
  path = Path(value)
  is_path = '/' in value or os.sep in value
  if is_path and path.suffix in ('.toml', '.json') and path.is_file():
    try:
      return load_spec(path, None).name
    except typer.BadParameter as exc:
      raise typer.BadParameter(exc.message, param_hint='name') from exc
  return value


def load_spec(file: Path, name: str | None) -> 'StackSpec':
  """A stack spec from a JSON or TOML file: `tasks`, or `kind` and `params`."""
  import pydantic

  from tribulnation.engine.manager.stack_wire import kind_or_tasks
  from tribulnation.engine.stacks.model import StackSpec

  try:
    raw: dict[str, Any] = (
      tomllib.loads(file.read_text())
      if file.suffix == '.toml'
      else json.loads(file.read_text())
    )
  except ValueError as exc:
    raise typer.BadParameter(f'{file}: {exc}', param_hint='file') from exc
  if name is not None:
    raw['name'] = name
  if 'name' not in raw:
    raise typer.BadParameter('the file has no name; pass --name', param_hint='file')
  try:
    spec = pydantic.TypeAdapter(StackSpec).validate_python(raw)
    kind_or_tasks(spec.kind, spec.params, spec.tasks)
  except (pydantic.ValidationError, ValueError) as exc:
    raise typer.BadParameter(str(exc), param_hint='file') from exc
  return spec


def load_kinds(config: Path, /) -> 'dict[str, type[Stack[Any]]]':
  """The stack kinds of a config's `[engine] stacks`, imported with its directory on `sys.path`.

  Raises:
    typer.Exit: 1 if the config doesn't validate or a target doesn't load.
  """
  import pydantic

  from tribulnation.engine.analysis.check import TargetError, config_kinds

  try:
    return config_kinds(config)
  except TargetError as exc:
    typer.echo(f'{config}: [engine] stacks {exc}', err=True)
    raise typer.Exit(1) from exc
  except (tomllib.TOMLDecodeError, pydantic.ValidationError) as exc:
    typer.echo(f'{config}: {exc}', err=True)
    raise typer.Exit(1) from exc


def echo_json(value: object):
  """Print a value as indented JSON."""
  from pydantic_core import to_jsonable_python

  typer.echo(json.dumps(to_jsonable_python(value), indent=2))


def run(url: str, actor: str, action: 'Callable[[StackClient], Awaitable[Any]]') -> Any:
  """Run one client call, exiting with the HTTP error or the rejected plan's reason."""
  import httpx
  from typed_core import HttpClient, NetworkError

  from tribulnation.engine.client import (
    BatchConflict,
    ClassStacksUnsupported,
    PlanConflict,
    StackClient,
  )

  async def call() -> object:
    """Open the client and run the action."""
    async with StackClient(url, HttpClient(), actor=actor) as client:
      return await action(client)

  try:
    return asyncio.run(call())
  except PlanConflict as exc:
    typer.echo(f'Rejected ({exc.reason}): {exc}', err=True)
    show(exc.response, as_json=False)
    raise typer.Exit(1) from exc
  except BatchConflict as exc:
    typer.echo(f'Rejected: {exc}', err=True)
    for plan in exc.batch['plans']:
      show_plan(plan)
    raise typer.Exit(1) from exc
  except httpx.HTTPStatusError as exc:
    typer.echo(f'Error {exc.response.status_code}: {exc.response.text}', err=True)
    raise typer.Exit(1) from exc
  except (NetworkError, ClassStacksUnsupported) as exc:
    typer.echo(f'Error: {exc}', err=True)
    raise typer.Exit(1) from exc
