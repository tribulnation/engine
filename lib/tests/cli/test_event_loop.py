"""`[daemon] loop`: parsed, resolved to a loop factory, and every engine process runs on it."""

from importlib.util import find_spec
from pathlib import Path
import asyncio
import importlib
import logging
import os
import sys

import pydantic
import pytest
import typer

from tribulnation.engine.config import EngineConfig
from tribulnation.engine.event_loop import (
  LoopUnavailable,
  describe,
  loop_factory,
  own_process_group,
)

cli = importlib.import_module('tribulnation.engine.cli.manager')
"""The module; `tribulnation.engine.cli.manager` as an attribute is the command."""

needs_uvloop = pytest.mark.skipif(
  find_spec('uvloop') is None, reason='uvloop not installed'
)
LOOPS = ['asyncio', pytest.param('uvloop', marks=needs_uvloop)]
"""Every event loop, uvloop's skipped without it."""


def test_loop_defaults_to_asyncio_and_loads_from_toml(tmp_path: Path):
  assert EngineConfig().daemon.loop == 'asyncio'
  path = tmp_path / 'engine.toml'
  path.write_text('[daemon]\nloop = "uvloop"\n')

  assert EngineConfig.load(path).daemon.loop == 'uvloop'


def test_unknown_loop_is_refused():
  with pytest.raises(pydantic.ValidationError):
    EngineConfig.model_validate({'daemon': {'loop': 'trio'}})


def test_asyncio_keeps_the_default_loop():
  assert loop_factory('asyncio') is None


@needs_uvloop
def test_uvloop_factory_makes_uvloop_loops():
  import uvloop

  assert loop_factory('uvloop') is uvloop.new_event_loop


def test_uvloop_without_uvloop_installed_says_how_to_install(
  monkeypatch: pytest.MonkeyPatch,
):
  monkeypatch.setitem(sys.modules, 'uvloop', None)

  with pytest.raises(LoopUnavailable, match=r'tribulnation-engine\[uvloop\]'):
    loop_factory('uvloop')


@pytest.mark.parametrize('loop', LOOPS)
def test_run_configured_runs_on_the_loop_and_logs_it(
  loop: str, caplog: pytest.LogCaptureFixture
):
  cfg = EngineConfig.model_validate({'daemon': {'loop': loop}})

  async def main() -> tuple[str, object]:
    running = asyncio.get_running_loop()
    return type(running).__module__.partition('.')[0], own_process_group()

  with caplog.at_level(logging.INFO, logger='tribulnation.engine.diagnostics'):
    package, group = cli.run_configured(main, cfg)

  assert package == loop
  assert group == (
    {'process_group': 0} if loop == 'asyncio' else {'preexec_fn': os.setpgrp}
  )
  (message,) = [r.getMessage() for r in caplog.records]
  assert message.startswith(f'event loop: {loop}')


def test_run_configured_exits_before_starting_without_uvloop(
  monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
  monkeypatch.setitem(sys.modules, 'uvloop', None)
  cfg = EngineConfig.model_validate({'daemon': {'loop': 'uvloop'}})
  called: list[str] = []

  async def main():
    called.append('main')

  with pytest.raises(typer.Exit) as exit:
    cli.run_configured(lambda: main(), cfg)

  assert exit.value.exit_code == 1
  assert called == []
  assert 'needs uvloop' in capsys.readouterr().err


def test_describe_names_the_stdlib_loop():
  loop = asyncio.new_event_loop()
  try:
    assert describe(loop) == f'asyncio ({type(loop).__name__})'
  finally:
    loop.close()


@needs_uvloop
def test_describe_names_uvloop_and_its_version():
  import uvloop

  loop = uvloop.new_event_loop()
  try:
    assert describe(loop) == f'uvloop {uvloop.__version__}'
  finally:
    loop.close()
