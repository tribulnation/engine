"""`engine manager` and `engine gateway`: `[daemon.gc]` is parsed, and applied on the loop once started."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing_extensions import Any
import importlib

import pytest

from tribulnation.engine import gc_tuning
from tribulnation.engine.config import EngineConfig
from tribulnation.engine.manager import Manager

cli = importlib.import_module('tribulnation.engine.cli.manager')
"""The module; `tribulnation.engine.cli.manager` as an attribute is the command."""
gateway_cli = importlib.import_module('tribulnation.engine.cli.gateway')
"""The module; `tribulnation.engine.cli.gateway` as an attribute is the command."""
worker_cli = importlib.import_module('tribulnation.engine.cli.worker')
"""The module; `tribulnation.engine.cli.worker` as an attribute is the command."""


def test_gc_config_defaults_and_toml(tmp_path: Path):
  defaults = EngineConfig().daemon.gc
  assert defaults.freeze_after_startup is True
  assert defaults.freeze_delay == 60.0
  assert defaults.thresholds == (700, 10, 100)
  path = tmp_path / 'engine.toml'
  path.write_text(
    '[daemon.gc]\nfreeze_after_startup = false\nfreeze_delay = 5\nthresholds = [1000, 20, 50]\n'
  )

  settings = EngineConfig.load(path).daemon.gc

  assert settings.freeze_after_startup is False
  assert settings.freeze_delay == 5.0
  assert settings.thresholds == (1000, 20, 50)


def fake_tuned_gc(calls: list[Any]):
  """A `tuned_gc` recording its settings, entry and exit."""

  @asynccontextmanager
  async def tuned_gc(
    *, thresholds: tuple[int, int, int] | None, freeze: bool, freeze_delay: float
  ) -> AsyncIterator[None]:
    calls.append(('tuned_gc', thresholds, freeze, freeze_delay))
    yield
    calls.append('gc exit')

  return tuned_gc


class FakeSDK:
  """Stands in for the gateway client."""

  async def __aexit__(self, *exc: object):
    pass


@pytest.mark.asyncio
async def test_manager_tunes_gc_around_serving_once_started(
  monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
  calls: list[Any] = []
  enter, exit = Manager.__aenter__, Manager.__aexit__

  async def connect_gateway(url: str) -> FakeSDK:
    return FakeSDK()

  async def entered(self: Manager) -> Manager:
    await enter(self)
    calls.append('started')
    return self

  async def serve(self: Manager, host: str, port: int):
    calls.append('serve')

  async def exited(self: Manager, *exc: Any):
    calls.append('stopped')
    await exit(self, *exc)

  monkeypatch.setattr(cli, 'connect_gateway', connect_gateway)
  monkeypatch.setattr(Manager, '__aenter__', entered)
  monkeypatch.setattr(Manager, 'serve', serve)
  monkeypatch.setattr(Manager, '__aexit__', exited)
  monkeypatch.setattr(gc_tuning, 'tuned_gc', fake_tuned_gc(calls))
  cfg = EngineConfig.model_validate({
    'daemon': {'db': str(tmp_path / 'engine.db'), 'gc': {'freeze_delay': 5}}
  })

  await cli._serve_manager(cfg, host=None, port=None, socket=None)

  assert calls == [
    'started',
    ('tuned_gc', (700, 10, 100), True, 5.0),
    'serve',
    'gc exit',
    'stopped',
  ]


@pytest.mark.asyncio
async def test_gateway_tunes_gc_around_serving(monkeypatch: pytest.MonkeyPatch):
  calls: list[Any] = []

  async def serve():
    calls.append('serve')

  monkeypatch.setattr(gc_tuning, 'tuned_gc', fake_tuned_gc(calls))
  cfg = EngineConfig.model_validate({'daemon': {'diagnostics': {'interval': 0}}})

  await gateway_cli.serve_instrumented(serve(), daemon=cfg.daemon)

  assert calls == [('tuned_gc', (700, 10, 100), True, 60.0), 'serve', 'gc exit']


@pytest.mark.asyncio
async def test_worker_freezes_before_running_tasks(
  monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
  from tribulnation.engine import workers

  calls: list[Any] = []

  class FakeWorker:
    """Records when it would start its tasks."""

    runtime = None

    def __init__(self, *args: object):
      pass

    async def run(self, path: str):
      calls.append('run')

  monkeypatch.setattr(workers, 'Worker', FakeWorker)
  monkeypatch.setattr(gc_tuning, 'tuned_gc', fake_tuned_gc(calls))
  cfg = EngineConfig.model_validate(
    {'daemon': {'db': str(tmp_path / 'engine.db'), 'diagnostics': {'interval': 0}}}
  )

  await worker_cli._run_worker(
    cfg, index=0, incarnation=1, coordinator='coordinator.sock', gateway=''
  )

  assert calls == [('tuned_gc', (700, 10, 100), True, 0), 'run', 'gc exit']
