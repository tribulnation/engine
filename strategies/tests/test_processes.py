"""Every entry of `PROCESSES` is an importable engine process, and `tn engine init` lists them all."""

from pathlib import Path
import tomllib

import pytest

from tribulnation.engine import BaseParams, Process, load_process, params_model
from tribulnation.engine.cli.init import init
from tribulnation.strategies import PROCESSES


@pytest.mark.parametrize('target', PROCESSES)
def test_target_is_a_process_with_params(target: str):
  """Each target names one module of the package and one `Process` with its own `Params` model."""
  module, _, name = target.partition(':')
  assert module.startswith('tribulnation.strategies.') and module.count('.') == 2
  [process] = load_process(target)
  assert issubclass(process, Process) and process.__name__ == name
  model = params_model(process)
  assert issubclass(model, BaseParams) and model is not BaseParams
  assert process.__dict__.get('Params') is model and model.__name__ == f'{name}Params'


def test_names_and_targets_are_unique():
  """No two strategies share a target or a process name."""
  names = [process.name for target in PROCESSES for process in load_process(target)]
  assert len(set(PROCESSES)) == len(PROCESSES)
  assert len(set(names)) == len(names)


def test_init_lists_every_strategy(tmp_path: Path):
  """`tn engine init` writes the example's process, then every strategy, into `engine.toml`."""
  init(tmp_path)
  config = tomllib.loads((tmp_path / 'engine.toml').read_text())
  assert config['engine']['processes'] == [
    'processes.depth_listener:DepthListener',
    *PROCESSES,
  ]
