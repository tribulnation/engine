"""CLI command: `engine manager`, the task manager HTTP API over an SDK gateway."""

from collections.abc import Callable, Coroutine
from typing_extensions import TYPE_CHECKING, Annotated, Any, TypeVar
from pathlib import Path
import asyncio
import logging
import os

import typer
from dotenv import load_dotenv

if TYPE_CHECKING:
  from tribulnation.engine.config import EngineConfig
  from tribulnation.engine.runtime import Runtime
  from tribulnation.engine.workers import Coordinator
  from tribulnation.sdk.gateway import ProxySDK

_MANAGER_LOGGERS = (
  'tribulnation.engine.manager',
  'tribulnation.engine.runtime',
  'tribulnation.engine.workers',
)
# Always silenced — they log at DEBUG/INFO but produce nothing actionable.
_QUIET_LOGGERS = ('aiosqlite', 'aiohttp.access', 'httpx', 'uvicorn.access')

_FMT = '%(asctime)s  %(name)-40s  %(message)s'
_DATEFMT = '%H:%M:%S'
_DIAGNOSTICS_LOGGER = 'tribulnation.engine.diagnostics'

T = TypeVar('T')


def manager(
  host: Annotated[
    str | None, typer.Option('--host', help='Host to bind (overrides engine.toml).')
  ] = None,
  port: Annotated[
    int | None,
    typer.Option('--port', '-p', help='Port to bind (overrides engine.toml).'),
  ] = None,
  socket: Annotated[
    str | None,
    typer.Option(
      '--socket', '-s', help='Gateway Unix socket path (overrides engine.toml).'
    ),
  ] = None,
  config: Annotated[
    Path, typer.Option('--config', '-c', help='Path to TOML config file.')
  ] = Path('engine.toml'),
  workers: Annotated[
    int | None,
    typer.Option(
      '--workers',
      '-w',
      min=0,
      help='Worker processes that run the tasks; 0 runs them in the manager '
      '(overrides engine.toml).',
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
  """Start the task manager HTTP API."""
  _configure_logging(verbose)
  load_dotenv(config.parent / '.env')

  from tribulnation.engine.config import EngineConfig

  cfg = EngineConfig.load(config)
  apply_log_levels(cfg)
  try:
    run_configured(
      lambda: _run_manager(
        cfg,
        config,
        host=host,
        port=port,
        socket=socket,
        workers=workers,
        verbose=verbose,
      ),
      cfg,
    )
  except GatewayUnavailable as exc:
    typer.echo(f'Error: {exc}', err=True)
    raise typer.Exit(1) from exc


async def _run_manager(
  cfg: 'EngineConfig',
  config: Path,
  *,
  host: str | None,
  port: int | None,
  socket: str | None,
  workers: int | None = None,
  verbose: int = 0,
):
  """Connect to the gateway, or start the workers, then serve the manager until shutdown.

  Tasks stop when the manager (and its runtime) exits, before the gateway
  client closes (docs: concepts/workers.md#the-gateway). An external gateway is never stopped here.
  """
  from tribulnation.engine.diagnostics import instrumented

  diagnostics = cfg.daemon.diagnostics
  count = cfg.daemon.workers if workers is None else workers
  async with instrumented(
    interval=diagnostics.interval, lag_interval=diagnostics.lag_interval
  ):
    if count:
      await _coordinate(
        cfg, config, host=host, port=port, socket=socket, workers=count, verbose=verbose
      )
    else:
      await _serve_manager(cfg, host=host, port=port, socket=socket)


async def _serve_manager(
  cfg: 'EngineConfig',
  *,
  host: str | None,
  port: int | None,
  socket: str | None,
):
  """Connect to the gateway, run the manager, then close the gateway client."""
  from tribulnation.engine.manager.task_state import TaskStates
  from tribulnation.engine.runtime import Runtime

  gateway_url = f'unix://{socket or cfg.daemon.socket}'
  sdk = await connect_gateway(gateway_url)
  durable = TaskStates(cfg.daemon.db)
  runtime = Runtime(sdk, durable=durable)
  try:
    await _serve(runtime, cfg, host=host, port=port)
  finally:
    durable.close()  # first: a failing gateway exit mustn't skip it
    await sdk.__aexit__(None, None, None)
    exit_if_stuck(runtime)


async def _coordinate(
  cfg: 'EngineConfig',
  config: Path,
  *,
  host: str | None,
  port: int | None,
  socket: str | None,
  workers: int,
  verbose: int,
):
  """Run the manager as the coordinator of `workers` worker processes (docs: internals/workers.md).

  Each worker connects to the gateway itself; the manager runs no task, so it
  needs no gateway client.
  """
  from tribulnation.engine.config import workers_socket
  from tribulnation.engine.workers import Coordinator

  from .command import engine_command

  gateway = socket or cfg.daemon.socket
  path = workers_socket(gateway)

  def command(index: int, incarnation: int) -> list[str]:
    return [
      *engine_command(),
      'worker',
      '--index',
      str(index),
      '--incarnation',
      str(incarnation),
      '--coordinator',
      path,
      '--socket',
      gateway,
      '--config',
      str(config),
      *(['-v'] * verbose),
    ]

  coordinator = Coordinator(workers, path, command)
  await _serve(coordinator, cfg, host=host, port=port)


async def _serve(
  runtime: 'Runtime | Coordinator',
  cfg: 'EngineConfig',
  *,
  host: str | None,
  port: int | None,
):
  """Run the manager over `runtime` and serve its HTTP API until shutdown."""
  from tribulnation.engine.manager import Manager, Store

  bind_host = host or cfg.daemon.host
  bind_port = port or cfg.daemon.port
  manager = Manager(runtime=runtime, store=Store(cfg.daemon.db), config=cfg)
  async with manager, tuned_gc(cfg):
    print(
      f'Manager  http://{bind_host}:{bind_port}  '
      f'ws=ws://{bind_host}:{bind_port}/ws  db={cfg.daemon.db}',
      flush=True,
    )
    await manager.serve(bind_host, bind_port)


def run_configured(
  main: Callable[[], Coroutine[Any, Any, T]], cfg: 'EngineConfig'
) -> T:
  """`asyncio.run(main())` on the `[daemon] loop` event loop, which it logs first.

  `main` is called only once the loop is known to be available.

  Raises:
    typer.Exit: if that loop is unavailable (uvloop not installed).
  """
  from tribulnation.engine.event_loop import logged

  factory = configured_loop(cfg)
  return asyncio.run(logged(main()), loop_factory=factory)


def configured_loop(
  cfg: 'EngineConfig',
) -> Callable[[], asyncio.AbstractEventLoop] | None:
  """The `asyncio.run` loop factory of `[daemon] loop`; None for the stdlib's.

  Raises:
    typer.Exit: if that loop is unavailable (uvloop not installed).
  """
  from tribulnation.engine.event_loop import LoopUnavailable, loop_factory

  try:
    return loop_factory(cfg.daemon.loop)
  except LoopUnavailable as exc:
    typer.echo(f'Error: {exc}', err=True)
    raise typer.Exit(1) from exc


def tuned_gc(cfg: 'EngineConfig', *, before_tasks: bool = False):
  """`[daemon.gc]` around serving, entered once the manager started the configured tasks.

  The freeze runs on the loop after `freeze_delay`, while serving, and is
  cancelled if the manager stops first. A worker passes `before_tasks` and
  freezes at once, so no task attempt is frozen and kept after a restart.
  """
  from tribulnation.engine import gc_tuning

  settings = cfg.daemon.gc
  return gc_tuning.tuned_gc(
    thresholds=settings.thresholds,
    freeze=settings.freeze_after_startup,
    freeze_delay=0 if before_tasks else settings.freeze_delay,
  )


def exit_if_stuck(runtime: 'Runtime | Coordinator'):
  """Exit the process now if a run ignored every cancellation.

  Leaving `asyncio.run` would cancel it once more and wait for it forever; the
  store is closed and every task recorded by now.
  """
  if not (stuck := runtime.stuck()):
    return
  keys = ', '.join(f'{task.process.name}/{task.id}' for task in stuck)
  logging.getLogger(__name__).error(
    'runs still running after shutdown: %s; exiting', keys
  )
  logging.shutdown()
  os._exit(1)


async def connect_gateway(
  url: str, *, attempts: int = 30, delay: float = 0.5
) -> 'ProxySDK':
  """Connect to the SDK gateway at `url`, retrying a bounded number of times.

  Args:
    url: Gateway endpoint, e.g. `unix:///tmp/engine-gateway.sock`.
    attempts: Connection attempts before giving up.
    delay: Seconds between attempts.

  Raises:
    GatewayUnavailable: if no attempt succeeds.
  """
  from tribulnation.sdk.gateway import ProxySDK

  log = logging.getLogger(__name__)
  for attempt in range(1, attempts + 1):
    sdk = ProxySDK.at(url)
    try:
      await sdk.__aenter__()
      return sdk
    except Exception as exc:
      # A failed enter releases what it acquired; exiting again would raise.
      if attempt == attempts:
        raise GatewayUnavailable(
          f'gateway not available at {url} after {attempts} attempts: {exc}'
        ) from exc
      log.debug('gateway not ready at %s, retrying (%d/%d)...', url, attempt, attempts)
      await asyncio.sleep(delay)
  raise GatewayUnavailable(f'gateway not available at {url}')


class GatewayUnavailable(RuntimeError):
  """The SDK gateway endpoint could not be reached at startup."""


def _configure_logging(verbose: int):
  """Apply the requested manager verbosity."""
  if verbose >= 2:
    logging.basicConfig(level=logging.DEBUG, format=_FMT, datefmt=_DATEFMT)
  elif verbose:
    handler = logging.StreamHandler()
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter(_FMT, datefmt=_DATEFMT))
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    root.addHandler(handler)
    for name in _MANAGER_LOGGERS:
      logging.getLogger(name).setLevel(logging.DEBUG)
  for name in _QUIET_LOGGERS:
    logging.getLogger(name).setLevel(logging.WARNING)
  show_diagnostics(verbose)


def show_diagnostics(verbose: int):
  """Print the periodic diagnostics summaries at every verbosity.

  Without `-v` no handler prints INFO records (the runtime's attempt handler
  drops records outside attempts), so the diagnostics logger gets its own.
  """
  diagnostics = logging.getLogger(_DIAGNOSTICS_LOGGER)
  diagnostics.setLevel(logging.INFO)
  if not verbose:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(_FMT, datefmt=_DATEFMT))
    diagnostics.addHandler(handler)


def apply_log_levels(cfg: 'EngineConfig'):
  """Set the loggers named by `[logging] levels` and `ENGINE_LOG_LEVELS`.

  Without a root handler (no `-v`) nothing prints below WARNING, so each configured
  logger without a configured ancestor gets its own handler, as the diagnostics logger
  does.

  Raises:
    typer.Exit: if `ENGINE_LOG_LEVELS` is malformed.
  """
  try:
    levels = cfg.logging.resolved()
  except ValueError as exc:
    typer.echo(f'Error: {exc}', err=True)
    raise typer.Exit(1) from exc
  bare = not logging.getLogger().handlers
  for name, level in levels.items():
    logger = logging.getLogger(name)
    logger.setLevel(level)
    if bare and not any(name.startswith(f'{other}.') for other in levels):
      handler = logging.StreamHandler()
      handler.setFormatter(logging.Formatter(_FMT, datefmt=_DATEFMT))
      logger.addHandler(handler)
