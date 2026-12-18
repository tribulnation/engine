"""CLI command: `engine gateway`, the SDK gateway configured from `engine.toml`."""

from collections.abc import Coroutine
from typing_extensions import TYPE_CHECKING, Annotated, Any
from pathlib import Path
import logging
import os
import socket

import typer
from dotenv import load_dotenv

from .manager import apply_log_levels, run_configured, show_diagnostics

if TYPE_CHECKING:
  from tribulnation.engine.config import DaemonConfig

_GATEWAY_LOGGERS = ('tribulnation.sdk.gateway.server',)

_FMT = '%(asctime)s  %(name)-40s  %(message)s'
_DATEFMT = '%H:%M:%S'


def gateway(
  socket: Annotated[
    str | None,
    typer.Option('--socket', '-s', help='Unix socket path (overrides engine.toml).'),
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
  """Start the SDK gateway on a Unix socket, configured from engine.toml.

  Equivalent to `tn gateway`, but reads the accounts tables and the daemon
  socket of the engine config instead of sdk.toml.
  """
  _configure_logging(verbose)
  load_dotenv(config.parent / '.env')

  from tribulnation.sdk import MarketSDK
  from tribulnation.sdk.gateway.server import run_gateway
  from tribulnation.engine.config import EngineConfig

  cfg = EngineConfig.load(config)
  apply_log_levels(cfg)
  path = socket or cfg.daemon.socket
  try:
    ensure_socket_free(path)
  except GatewaySocketInUse as exc:
    typer.echo(f'Error: {exc}', err=True)
    raise typer.Exit(1) from exc
  sdk = MarketSDK(accounts=cfg.accounts)
  if any(
    getattr(account, 'login', None) == 'browser' for account in cfg.accounts.values()
  ):
    from tribulnation.sdk.gateway.config import browser_config

    auth = browser_config(config)
    run_configured(
      lambda: serve_instrumented(
        run_gateway(path, sdk, browser=auth), daemon=cfg.daemon
      ),
      cfg,
    )
  else:
    run_configured(
      lambda: serve_instrumented(run_gateway(path, sdk), daemon=cfg.daemon), cfg
    )


async def serve_instrumented(
  main: Coroutine[Any, Any, None], *, daemon: 'DaemonConfig'
):
  """Await `main` under the periodic diagnostics summaries and `[daemon.gc]`.

  The freeze runs on the loop `freeze_delay` after `main` starts, once the
  gateway serves and its venue clients are connected.
  """
  from tribulnation.engine.diagnostics import instrumented
  from tribulnation.engine.gc_tuning import tuned_gc

  diagnostics, settings = daemon.diagnostics, daemon.gc
  async with (
    instrumented(
      interval=diagnostics.interval,
      lag_interval=diagnostics.lag_interval,
      metrics=False,
    ),
    tuned_gc(
      thresholds=settings.thresholds,
      freeze=settings.freeze_after_startup,
      freeze_delay=settings.freeze_delay,
    ),
  ):
    await main


def ensure_socket_free(path: str):
  """Refuse to launch a managed gateway on a socket something is listening on.

  The SDK's `run_gateway` unlinks an existing socket file before binding, which
  would take over an external gateway (docs: concepts/workers.md#the-gateway). A file that accepts no
  connection (a stale socket) is left for the SDK to replace.

  Raises:
    GatewaySocketInUse: if a connection to `path` succeeds.
  """
  if not os.path.exists(path):
    return
  with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
    probe.settimeout(1.0)
    try:
      probe.connect(path)
    except OSError:
      return
  raise GatewaySocketInUse(
    f'a gateway is already listening on {path}; refusing to replace it. '
    f'To use that gateway, run `tn engine manager --socket {path}`.'
  )


class GatewaySocketInUse(RuntimeError):
  """Something is already listening on the managed gateway's socket."""


def _configure_logging(verbose: int):
  """Apply the requested gateway verbosity."""
  if verbose >= 2:
    logging.basicConfig(level=logging.DEBUG, format=_FMT, datefmt=_DATEFMT)
  elif verbose:
    handler = logging.StreamHandler()
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter(_FMT, datefmt=_DATEFMT))
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    root.addHandler(handler)
    for name in _GATEWAY_LOGGERS:
      logging.getLogger(name).setLevel(logging.DEBUG)
  show_diagnostics(verbose)
