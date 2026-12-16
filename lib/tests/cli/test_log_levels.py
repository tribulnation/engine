"""`[logging] levels` and `ENGINE_LOG_LEVELS`: parsed, merged and applied at startup."""

from collections.abc import Iterator
from pathlib import Path
import importlib
import logging

import pytest
import typer

from tribulnation.engine.config import EngineConfig, LoggingConfig

cli = importlib.import_module('tribulnation.engine.cli.manager')
"""The module; `tribulnation.engine.cli.manager` as an attribute is the command."""


@pytest.fixture
def loggers() -> Iterator[None]:
  """Reset the test loggers afterwards."""
  yield
  for name in ('test.venue', 'test.venue.fills', 'test.other'):
    logger = logging.getLogger(name)
    logger.setLevel(logging.NOTSET)
    logger.handlers.clear()


def without_root_handler(monkeypatch: pytest.MonkeyPatch):
  """No root handler, as without `-v`. Called in the test body: pytest attaches its
  capture handlers to the root logger after fixtures are set up."""
  monkeypatch.setattr(logging.getLogger(), 'handlers', [])


def test_levels_default_to_none_and_load_from_toml(tmp_path: Path):
  assert EngineConfig().logging.levels == {}
  path = tmp_path / 'engine.toml'
  path.write_text('[logging]\nlevels = { "test.venue" = "INFO" }\n')

  assert EngineConfig.load(path).logging.levels == {'test.venue': 'INFO'}


def test_unknown_level_in_toml_is_refused(tmp_path: Path):
  path = tmp_path / 'engine.toml'
  path.write_text('[logging]\nlevels = { "test.venue" = "LOUD" }\n')

  with pytest.raises(ValueError):
    EngineConfig.load(path)


def test_env_overrides_per_logger():
  config = LoggingConfig(levels={'test.venue': 'INFO', 'test.other': 'ERROR'})
  env = {'ENGINE_LOG_LEVELS': 'test.venue=debug, test.new=WARNING,'}

  assert config.resolved(env) == {
    'test.venue': 'DEBUG',
    'test.other': 'ERROR',
    'test.new': 'WARNING',
  }


@pytest.mark.parametrize('value', ['test.venue', '=INFO', 'test.venue=LOUD'])
def test_malformed_env_is_refused(value: str):
  with pytest.raises(ValueError, match='ENGINE_LOG_LEVELS'):
    LoggingConfig().resolved({'ENGINE_LOG_LEVELS': value})


def test_configured_info_prints_without_verbose(
  loggers: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
  """A logger set to INFO gets a handler, so its INFO records print; others don't."""
  without_root_handler(monkeypatch)
  cfg = EngineConfig(logging=LoggingConfig(levels={'test.venue': 'INFO'}))

  cli.apply_log_levels(cfg)
  logging.getLogger('test.venue.fills').info('fill: a first, b +12 ms')
  logging.getLogger('test.other').info('not configured')

  err = capsys.readouterr().err
  assert 'fill: a first, b +12 ms' in err
  assert 'not configured' not in err


def test_nested_loggers_print_once(
  loggers: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
  without_root_handler(monkeypatch)
  cfg = EngineConfig(
    logging=LoggingConfig(levels={'test.venue': 'INFO', 'test.venue.fills': 'DEBUG'})
  )

  cli.apply_log_levels(cfg)
  logging.getLogger('test.venue.fills').debug('once')

  assert capsys.readouterr().err.count('once') == 1
  assert logging.getLogger('test.venue.fills').level == logging.DEBUG


def test_existing_root_handler_is_reused(loggers: None):
  """With `-v` the root handler prints them; no second handler."""
  cfg = EngineConfig(logging=LoggingConfig(levels={'test.venue': 'INFO'}))

  cli.apply_log_levels(cfg)

  assert logging.getLogger('test.venue').handlers == []
  assert logging.getLogger('test.venue').level == logging.INFO


def test_malformed_env_exits(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setenv('ENGINE_LOG_LEVELS', 'nonsense')

  with pytest.raises(typer.Exit):
    cli.apply_log_levels(EngineConfig())
