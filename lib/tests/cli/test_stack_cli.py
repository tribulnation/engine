"""`tn engine stack`: kind files, `kinds`, and `check` offline (docs: reference/cli.md#stacks)."""

from pathlib import Path
from typing_extensions import Any, cast
import asyncio
import json
import re

import pytest
import typer
from typer.testing import CliRunner

from tribulnation.engine.cli import app
from tribulnation.engine.cli import stack as cli
from tribulnation.engine.cli.stack import load_spec
from tribulnation.engine.manager.stack_api import stack_kinds
from tribulnation.engine.manager.stack_wire import PlanResponse
from tribulnation.engine.stacks.model import (
  ApplyResult,
  Finding,
  Plan,
  StackSpec,
  StackState,
)

runner = CliRunner()

KINDS = '''
from typing import Literal

from pydantic import BaseModel

from tribulnation.engine import DesiredTask, Finding, Stack


class PairParams(BaseModel):
  market: str
  size: int = 1
  note: str | None = None
  side: Literal['buy', 'sell'] = 'buy'
  tags: dict[str, str] = {}


class Pair(Stack[PairParams], kind='pair'):
  """A feed and a hedger on one market.

  More text.
  """

  def check(self) -> list[Finding]:
    found = []
    if self.stack_name != self.params.market:
      found.append(Finding.error('name', 'name the stack after its market'))
    if self.params.size > 10:
      found.append(Finding.warning('big', 'big size'))
    return found

  def tasks(self) -> list[DesiredTask]:
    market = self.params.market
    return [
      DesiredTask(process='feed', id=market),
      DesiredTask(process='hedger', id=market, params={'size': self.params.size}),
    ]
'''


@pytest.fixture
def config(tmp_path: Path) -> Path:
  """An `engine.toml` whose `[engine] stacks` names `Pair`, in its own module."""
  (tmp_path / 'cli_stack_kinds.py').write_text(KINDS)
  path = tmp_path / 'engine.toml'
  path.write_text('[engine]\nstacks = ["cli_stack_kinds:Pair"]\n')
  return path


def write(path: Path, body: dict[str, Any]) -> Path:
  """A JSON stack file."""
  path.write_text(json.dumps(body))
  return path


def check(file: Path, config: Path) -> Any:
  """Run `stack check FILE -c CONFIG`."""
  return runner.invoke(app, ['stack', 'check', str(file), '-c', str(config)])


def test_kind_files_take_kind_and_params(tmp_path: Path):
  toml = tmp_path / 'btc.toml'
  toml.write_text('name = "btc"\nkind = "pair"\n[params]\nmarket = "btc"\n')
  spec = load_spec(toml, None)
  assert (spec.kind, spec.params, spec.tasks) == ('pair', {'market': 'btc'}, ())

  tasks = [{'process': 'p', 'id': 'i'}]
  for bad in ({'kind': 'pair'}, {'kind': 'pair', 'params': {}, 'tasks': tasks}):
    with pytest.raises(typer.BadParameter):
      load_spec(write(tmp_path / 'bad.json', {'name': 'x', **bad}), None)


class Recorder:
  """A fake `StackClient`: records each write and returns an empty plan, then applies it."""

  def __init__(self):
    self.calls: list[tuple[str, str, dict[str, Any]]] = []

  def respond(self, method: str, name: str, **kwargs: Any) -> PlanResponse:
    self.calls.append((method, name, kwargs))
    response: PlanResponse = {'plan': Plan(stack=name, token='t')}
    if kwargs.get('confirm') is not None:
      response['result'] = ApplyResult(ok=True)
    return response

  async def pause(self, name: str, **kwargs: Any) -> PlanResponse:
    return self.respond('pause', name, **kwargs)

  async def put(self, spec: StackSpec, **kwargs: Any) -> PlanResponse:
    return self.respond('put', spec.name, **kwargs)

  async def pause_all(self) -> dict[str, Any]:
    self.calls.append(('pause_all', '', {}))
    plans = [
      Plan(stack='btc', token='a', pause=True),
      Plan(stack='feeds', token='b', pause=True),
    ]
    return {'action': 'pause', 'token': 't', 'plans': plans}

  async def apply_all(self, batch: dict[str, Any]) -> dict[str, Any]:
    self.calls.append(('apply_all', batch['action'], {'token': batch['token']}))
    results = {
      'btc': ApplyResult(ok=True),
      'feeds': ApplyResult(ok=False, reason='boom'),
    }
    return {**batch, 'results': results}


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
  """Every client call of the CLI goes to a `Recorder`."""
  client = Recorder()
  monkeypatch.setattr(
    cli, 'run', lambda url, actor, action: asyncio.run(action(client))
  )
  return client


def test_a_stack_name_may_be_a_stack_file(
  tmp_path: Path, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
):
  file = write(tmp_path / 'stack.json', {'name': 'btc', 'kind': 'pair', 'params': {}})
  result = runner.invoke(app, ['stack', 'pause', str(file), '--yes'])
  assert result.exit_code == 0, result.output
  assert {name for _, name, _ in recorder.calls} == {'btc'}

  recorder.calls.clear()
  nameless = write(tmp_path / 'nameless.json', {'kind': 'pair', 'params': {}})
  result = runner.invoke(app, ['stack', 'pause', str(nameless)])
  assert result.exit_code == 2
  assert 'Invalid value for name: the file has no name' in result.output
  assert recorder.calls == []

  # A bare argument is a stack name, even when a file of that name exists.
  monkeypatch.chdir(tmp_path)
  write(tmp_path / 'prod.json', {'name': 'btc', 'kind': 'pair', 'params': {}})
  result = runner.invoke(app, ['stack', 'pause', 'prod.json', '--yes'])
  assert result.exit_code == 0, result.output
  assert {name for _, name, _ in recorder.calls} == {'prod.json'}
  recorder.calls.clear()
  result = runner.invoke(app, ['stack', 'pause', './prod.json', '--yes'])
  assert result.exit_code == 0, result.output
  assert {name for _, name, _ in recorder.calls} == {'btc'}


def test_a_plan_shows_findings_whatever_their_errors(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  errors = (
    Finding.error('count', 'three errors', errors=3),
    Finding.error('names', 'some errors', errors=['a', 'b']),
    Finding.error(
      'mixed', 'mixed errors', errors=[{'loc': ['size'], 'msg': 'bad'}, 'c']
    ),
  )
  response: PlanResponse = {'plan': Plan(stack='btc', token='t', errors=errors)}
  monkeypatch.setattr(cli, 'run', lambda url, actor, action: response)
  file = write(tmp_path / 'btc.json', {'name': 'btc', 'tasks': []})
  result = runner.invoke(app, ['stack', 'plan', str(file)])
  assert result.exit_code == 1, result.output
  assert result.exception is None or isinstance(result.exception, SystemExit)
  assert result.output.splitlines() == [
    'Plan for stack btc (token t)',
    '  no steps',
    '  ERROR count: three errors',
    '  ERROR names: some errors',
    '  ERROR mixed: mixed errors',
    '      size: bad',
  ]


def test_list_shows_the_kind(monkeypatch: pytest.MonkeyPatch):
  states = [
    StackState(spec=StackSpec(name='btc', kind='pair', params={}), status='applied'),
    StackState(spec=StackSpec(name='infra'), status='applied'),
  ]
  monkeypatch.setattr(cli, 'run', lambda url, actor, action: states)
  result = runner.invoke(app, ['stack', 'list'])
  assert [line.split() for line in result.output.splitlines()] == [
    ['btc', 'applied', '0', 'tasks', 'kind:', 'pair'],
    ['infra', 'applied', '0', 'tasks'],
  ]


def test_kinds_lists_each_kind_with_its_summary_and_fields(
  config: Path, monkeypatch: pytest.MonkeyPatch
):
  kinds = cli.load_kinds(config)
  listed = stack_kinds(cast(Any, type('Stacks', (), {'kinds': kinds})))
  monkeypatch.setattr(cli, 'run', lambda url, actor, action: listed)
  result = runner.invoke(app, ['stack', 'kinds'])
  assert result.output.splitlines() == [
    'pair                     A feed and a hedger on one market.',
    '  market: string (required)',
    '  size: integer = 1',
    '  note: string | null = null',
    '  side: "buy" | "sell" = "buy"',
    '  tags: dict[string, string] = {}',
  ]


def test_check_expands_a_kind_file_offline(tmp_path: Path, config: Path):
  btc = {'name': 'btc', 'kind': 'pair', 'params': {'market': 'btc', 'size': 11}}
  result = check(write(tmp_path / 'btc.json', btc), config)
  assert result.exit_code == 0, result.output
  assert result.output.splitlines() == [
    '  feed/btc {}',
    '  hedger/btc {"size": 11}',
    '  WARN  pair.big: big size',
    'btc (pair): 2 tasks, 0 errors, 1 warnings',
  ]


def test_check_exits_1_on_errors(tmp_path: Path, config: Path):
  eth = {'name': 'eth', 'kind': 'pair', 'params': {'market': 'btc'}}
  result = check(write(tmp_path / 'eth.json', eth), config)
  assert result.exit_code == 1
  assert result.output.splitlines() == [
    '  ERROR pair.name: name the stack after its market',
    'eth (pair): not expanded, 1 errors, 0 warnings',
  ]

  bad = {'name': 'btc', 'kind': 'pair', 'params': {'size': 'x'}}
  result = check(write(tmp_path / 'bad.json', bad), config)
  assert result.exit_code == 1
  assert result.output.splitlines()[:3] == [
    '  ERROR engine.invalid-stack-params: pair: invalid params: 2 error(s)',
    '      market: Field required',
    '      size: Input should be a valid integer, unable to parse string as an integer',
  ]


def test_check_refuses_plain_files_and_bad_targets(tmp_path: Path, config: Path):
  result = check(write(tmp_path / 'plain.json', {'name': 'btc', 'tasks': []}), config)
  assert result.exit_code == 2
  assert 'not a class stack' in result.output

  broken = tmp_path / 'broken.toml'
  broken.write_text('[engine]\nstacks = ["cli_stack_kinds:Nope"]\n')
  file = write(tmp_path / 'btc.json', {'name': 'btc', 'kind': 'pair', 'params': {}})
  result = check(file, broken)
  assert result.exit_code == 1
  assert "[engine] stacks 'cli_stack_kinds:Nope'" in result.output


def plain(text: str, /) -> str:
  """CLI output without colours, panel borders or line wrapping."""
  text = re.sub(r'\x1b\[[0-9;]*m', '', text)
  return ' '.join(re.sub(r'[│╭╮╰╯─]', ' ', text).split())


def test_pause_all_shows_every_plan_asks_once_and_reports_each_stack(
  recorder: Recorder,
):
  result = runner.invoke(app, ['stack', 'pause', '--all', '--yes'])
  assert result.exit_code == 1  # one stack failed
  assert 'Pause stack btc (token a)' in result.output
  assert 'Pause stack feeds (token b)' in result.output
  assert 'FAILED  feeds: boom' in result.output
  assert [c[0] for c in recorder.calls] == ['pause_all', 'apply_all']


@pytest.mark.parametrize('args', [['btc', '--all'], []])
def test_pause_takes_a_name_or_all(recorder: Recorder, args: list[str]):
  result = runner.invoke(app, ['stack', 'pause', *args])
  assert result.exit_code == 2
  assert 'give a stack name or --all' in plain(result.output)
  assert recorder.calls == []
