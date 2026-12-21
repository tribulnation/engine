"""CLI command: `engine worker`, one worker process of a multi-worker engine (docs: internals/workers.md).

The manager starts its workers with it; it's not meant to be run by hand.
"""

from typing_extensions import TYPE_CHECKING, Annotated
from pathlib import Path
import logging

import typer
from dotenv import load_dotenv

from .manager import (
  _DATEFMT,
  _DIAGNOSTICS_LOGGER,
  _MANAGER_LOGGERS,
  _QUIET_LOGGERS,
  apply_log_levels,
  connect_gateway,
  exit_if_stuck,
  run_configured,
  tuned_gc,
)

if TYPE_CHECKING:
  from tribulnation.engine.config import EngineConfig


def worker(
  index: Annotated[int, typer.Option('--index', help='This worker, from 0.')],
  coordinator: Annotated[
    str, typer.Option('--coordinator', help="The coordinator's Unix socket.")
  ],
  incarnation: Annotated[
    int, typer.Option('--incarnation', help='Which launch of this worker this is.')
  ] = 1,
  socket: Annotated[
    str | None,
    typer.Option(
      '--socket',
      '-s',
      help="Gateway Unix socket path (overrides engine.toml); '' for none.",
    ),
  ] = None,
  config: Annotated[
    Path, typer.Option('--config', '-c', help='Path to TOML config file.')
  ] = Path('engine.toml'),
  verbose: Annotated[
    int,
    typer.Option(
      '--verbose',
      '-v',
      count=True,
      help='Increase log verbosity. Repeat for all debug output.',
    ),
  ] = 0,
):
  """Run one worker of the engine, started by the manager."""
  _configure_logging(verbose, index)
  load_dotenv(config.parent / '.env')

  from tribulnation.engine.config import EngineConfig

  cfg = EngineConfig.load(config) if config.exists() else EngineConfig()
  apply_log_levels(cfg)
  gateway = cfg.daemon.socket if socket is None else socket
  run_configured(
    lambda: _run_worker(
      cfg,
      index=index,
      incarnation=incarnation,
      coordinator=coordinator,
      gateway=gateway,
    ),
    cfg,
  )


async def _run_worker(
  cfg: 'EngineConfig', *, index: int, incarnation: int, coordinator: str, gateway: str
):
  """Connect to the gateway, then serve the coordinator until it says exit or goes away.

  Tasks stop before the gateway client closes (docs: concepts/workers.md#the-gateway).
  """
  from tribulnation.engine.diagnostics import instrumented
  from tribulnation.engine.manager.task_state import TaskStates
  from tribulnation.engine.metrics.builtin import METRICS_DROPPED
  from tribulnation.engine.metrics.registry import registry
  from tribulnation.engine.workers import Worker

  registry.enabled = cfg.daemon.metrics.enabled
  registry.max_keys = cfg.daemon.metrics.max_series
  METRICS_DROPPED.of().inc(0)  # 0 from the start, not "no data"
  diagnostics = cfg.daemon.diagnostics
  async with instrumented(
    interval=diagnostics.interval, lag_interval=diagnostics.lag_interval
  ):
    sdk = await connect_gateway(f'unix://{gateway}') if gateway else None
    durable = TaskStates(cfg.daemon.db)
    worker = Worker(sdk, index, incarnation, durable)
    try:
      async with tuned_gc(cfg, before_tasks=True):
        await worker.run(coordinator)
    finally:
      durable.close()  # first: a failing gateway exit mustn't skip it
      if sdk is not None:
        await sdk.__aexit__(None, None, None)
      if worker.runtime is not None:
        exit_if_stuck(worker.runtime)


def _configure_logging(verbose: int, index: int):
  """The manager's verbosity, with every line marked with the worker.

  Without `-v`, warnings and the diagnostics summaries print, as the manager's
  do; task logs go to the manager's store either way.
  """
  fmt = f'%(asctime)s  w{index}  %(name)-40s  %(message)s'
  if verbose >= 2:
    logging.basicConfig(level=logging.DEBUG, format=fmt, datefmt=_DATEFMT)
  else:
    handler = logging.StreamHandler()
    handler.setLevel(logging.DEBUG if verbose else logging.WARNING)
    handler.setFormatter(logging.Formatter(fmt, datefmt=_DATEFMT))
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    root.addHandler(handler)
    if verbose:
      for name in _MANAGER_LOGGERS:
        logging.getLogger(name).setLevel(logging.DEBUG)
  for name in _QUIET_LOGGERS:
    logging.getLogger(name).setLevel(logging.WARNING)
  diagnostics = logging.getLogger(_DIAGNOSTICS_LOGGER)
  diagnostics.setLevel(logging.INFO)
  if not verbose:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(fmt, datefmt=_DATEFMT))
    diagnostics.addHandler(handler)
    diagnostics.propagate = False
