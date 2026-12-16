"""CLI command: `engine sim`, the task manager and dashboard in-process over the simulated venue."""

from typing_extensions import TYPE_CHECKING, Annotated
from pathlib import Path
import asyncio
import logging
import signal

import typer

from .manager import apply_log_levels, show_diagnostics

if TYPE_CHECKING:
  from tribulnation.engine.config import EngineConfig

_FMT = '%(asctime)s  %(name)-40s  %(message)s'
_DATEFMT = '%H:%M:%S'


log = logging.getLogger(__name__)


def sim(
  config: Annotated[
    Path,
    typer.Option('--config', '-c', help='Path to TOML config file with a [sim] table.'),
  ] = Path('engine.sim.toml'),
  host: Annotated[
    str | None, typer.Option('--host', help='Host to bind (overrides engine.toml).')
  ] = None,
  port: Annotated[
    int | None,
    typer.Option('--port', '-p', help='Port to bind (overrides engine.toml).'),
  ] = None,
  duration: Annotated[
    float | None,
    typer.Option(
      '--duration', '-d', help='Stop after this many seconds (default: until Ctrl-C).'
    ),
  ] = None,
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
  """Run the manager, its dashboard and the configured tasks on the simulated venue.

  No gateway and no real orders: every account is a `[sim.accounts.*]` entry of
  the config, and its markets are simulated in this process.
  """
  level = (
    logging.DEBUG if verbose >= 2 else logging.INFO if verbose else logging.WARNING
  )
  logging.basicConfig(level=level, format=_FMT, datefmt=_DATEFMT)
  show_diagnostics(verbose)
  try:
    asyncio.run(
      serve_sim(
        config,
        host=host,
        port=port,
        duration=duration,
      )
    )
  except (ValueError, FileNotFoundError) as exc:
    typer.echo(f'Error: {exc}', err=True)
    raise typer.Exit(1) from exc


async def serve_sim(
  config: Path,
  *,
  host: str | None,
  port: int | None,
  duration: float | None,
):
  """Serve the manager over `SimMarkets` until shutdown, or for `duration` seconds.

  The run is a `SimSession`.
  """
  from tribulnation.engine.config import EngineConfig
  from tribulnation.engine.diagnostics import instrumented
  from tribulnation.engine.sim.harness import load

  if not config.exists():
    raise FileNotFoundError(f'Config file not found at "{config}"')
  cfg = EngineConfig.model_validate(load(config))
  apply_log_levels(cfg)
  bind_host, bind_port = host or cfg.daemon.host, port or cfg.daemon.port
  diagnostics = cfg.daemon.diagnostics
  # Process metrics (loop lag, CPU, RSS, GC) exist in sim too.
  async with instrumented(
    interval=diagnostics.interval, lag_interval=diagnostics.lag_interval
  ):
    await run_session(config, cfg, bind_host, bind_port, duration)


async def run_session(
  config: Path,
  cfg: 'EngineConfig',
  bind_host: str,
  bind_port: int,
  duration: float | None,
):
  """Open the `SimSession`, start its tasks and serve it until a signal or `duration`."""
  import uvicorn

  from tribulnation.engine.manager.server import Server
  from tribulnation.engine.sim.session import SimSession

  session = SimSession(config)
  await session.open()
  try:
    await session.start()
    venue = session.venue
    markets = ', '.join(venue.market_ids) if venue is not None else ''
    print(
      f'Sim manager  http://{bind_host}:{bind_port}  db={cfg.daemon.db}  '
      f'markets={markets}',
      flush=True,
    )
    print(f'sim panel: http://{bind_host}:{bind_port}/ (Sim tab)', flush=True)
    # A signal is how `serve` stops gracefully; the tasks then stop with `shutdown()`.
    loop = asyncio.get_running_loop()
    timer = (
      None
      if duration is None
      else loop.call_later(duration, signal.raise_signal, signal.SIGINT)
    )
    server = Server(
      uvicorn.Config(
        session,
        host=bind_host,
        port=bind_port,
        lifespan='off',
        timeout_graceful_shutdown=2,
      )
    )
    try:
      await server.serve()
    finally:
      if timer is not None:
        timer.cancel()
  finally:
    await session.stop()
    await session.close()
