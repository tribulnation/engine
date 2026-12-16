"""`tn engine check` and `tn engine graph` (docs: reference/cli.md#checking-a-configuration, reference/cli.md#the-graph-json)."""

from pathlib import Path
import json

from analysis_helpers import desk
from typer.testing import CliRunner

from tribulnation.engine.cli import app

runner = CliRunner()


def test_check_prints_the_colocation_groups_and_ok(tmp_path: Path):
  with desk(tmp_path) as config:
    result = runner.invoke(app, ['check', '-c', str(config)])
  assert result.exit_code == 0, result.output
  assert result.output.splitlines() == [
    'colocated: trader, order-book, feed',
    '3 processes, 3 tasks: ok',
  ]


def test_check_exits_1_on_an_error(tmp_path: Path):
  tasks = '[[tasks]]\nprocess = "feed"\nid = "btc"\nargs = {market = "hl::BTC"}\n'
  with desk(tmp_path, tasks, extra=', "desk.sloppy:Sloppy"') as config:
    result = runner.invoke(app, ['check', '-c', str(config)])
  assert result.exit_code == 1
  lines = result.output.splitlines()
  assert lines[0].startswith('desk/sloppy.py:31: error C013: ')
  assert any(line.startswith('desk/sloppy.py:18: warning W011: ') for line in lines)
  assert any(
    line.startswith('engine.toml: tasks[0] feed/btc: error C006: ') for line in lines
  )
  assert lines[-1] == '4 processes, 1 tasks: 8 error(s), 2 warning(s)'


def test_check_of_a_missing_config_exits_2(tmp_path: Path):
  result = runner.invoke(app, ['check', '-c', str(tmp_path / 'nope.toml')])
  assert result.exit_code == 2


def test_graph_prints_or_writes_the_json(tmp_path: Path):
  with desk(tmp_path) as config:
    printed = runner.invoke(app, ['graph', '-c', str(config)])
    out = tmp_path / 'graph.json'
    written = runner.invoke(app, ['graph', '-c', str(config), '-o', str(out)])
  assert printed.exit_code == 0 and written.exit_code == 0
  graph = json.loads(printed.stdout)
  assert graph['version'] == 3
  assert [p['name'] for p in graph['processes']] == ['trader', 'order-book', 'feed']
  assert json.loads(out.read_text()) == graph
