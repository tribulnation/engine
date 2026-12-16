"""`tn engine init`: the scaffolded files, and the built-in strategies listed when `tribulnation-strategies` is installed."""

from importlib.machinery import ModuleSpec
from pathlib import Path
import importlib
import sys
import tomllib
import types

import pytest

from tribulnation.engine import EngineConfig

init_cli = importlib.import_module('tribulnation.engine.cli.init')
TARGETS = ('tribulnation.strategies.grid:Grid', 'tribulnation.strategies.twap:Twap')


def installed(monkeypatch: pytest.MonkeyPatch, processes: tuple[str, ...] | None):
  """Make `tribulnation.strategies` importable with `processes`, or not installed when `None`."""
  if processes is None:
    monkeypatch.setitem(sys.modules, 'tribulnation.strategies', None)
  else:
    module = types.ModuleType('tribulnation.strategies')
    module.__spec__ = ModuleSpec('tribulnation.strategies', None)
    setattr(module, 'PROCESSES', processes)
    monkeypatch.setitem(sys.modules, 'tribulnation.strategies', module)


def test_without_strategies_the_config_is_unchanged(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """Without the package, engine.toml lists only the example, on one line, as before."""
  installed(monkeypatch, None)
  init_cli.init(tmp_path)
  text = (tmp_path / 'engine.toml').read_text()
  assert text == init_cli._TOML
  assert 'processes = ["processes.depth_listener:DepthListener"]\n' in text
  for name in ('.env', 'processes/__init__.py', 'processes/depth_listener.py'):
    assert (tmp_path / name).is_file()


def test_with_strategies_they_follow_the_example(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """With the package, its `PROCESSES` follow the example's entry, one per line, and the rest is unchanged."""
  installed(monkeypatch, TARGETS)
  init_cli.init(tmp_path)
  text = (tmp_path / 'engine.toml').read_text()
  data = tomllib.loads(text)
  assert data['engine']['processes'] == [
    'processes.depth_listener:DepthListener',
    *TARGETS,
  ]
  assert EngineConfig.model_validate(data).processes == data['engine']['processes']
  assert [line for line in text.splitlines() if 'tribulnation.strategies.' in line] == [
    f'  "{target}",' for target in TARGETS
  ]
  assert data == {
    **tomllib.loads(init_cli._TOML),
    'engine': {'processes': data['engine']['processes']},
  }


def test_deleting_a_line_drops_the_strategy(monkeypatch: pytest.MonkeyPatch):
  """Each strategy is one line of the list, so deleting it leaves valid TOML without it."""
  installed(monkeypatch, TARGETS)
  text = init_cli.engine_toml(init_cli.strategy_processes())
  kept = '\n'.join(line for line in text.splitlines() if 'grid' not in line)
  assert tomllib.loads(kept)['engine']['processes'] == [
    'processes.depth_listener:DepthListener',
    'tribulnation.strategies.twap:Twap',
  ]
