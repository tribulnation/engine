"""CLI command: `tn engine start`, launch gateway + manager as subprocesses."""

from typing_extensions import Annotated, Mapping, Sequence
from pathlib import Path
import asyncio
import logging
import os
import signal
import sys

import typer
from dotenv import load_dotenv

from .command import engine_command
from .gateway import GatewaySocketInUse, ensure_socket_free
from .manager import (
  _DIAGNOSTICS_LOGGER,
  apply_log_levels,
  configured_loop,
  run_configured,
)

PIDFILE = Path('.engine.pid')

_FMT = '%(asctime)s  %(levelname)s  %(message)s'
_DATEFMT = '%H:%M:%S'

# ANSI colour prefixes shown in the multiplexed output stream.
_PREFIX_GATEWAY = '\033[36m[gateway]\033[0m'
_PREFIX_MANAGER = '\033[33m[manager]\033[0m'


def start(
  host: Annotated[
    str | None, typer.Option('--host', help='Manager host (overrides engine.toml).')
  ] = None,
  port: Annotated[
    int | None,
    typer.Option('--port', '-p', help='Manager port (overrides engine.toml).'),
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
  detach: Annotated[
    bool, typer.Option('--detach', '-d', help='Run in the background.')
  ] = False,
  log: Annotated[
    Path, typer.Option('--log', help='Log file when running detached.')
  ] = Path('engine.log'),
  verbose: Annotated[
    int,
    typer.Option(
      '--verbose',
      '-v',
      count=True,
      help='Increase log verbosity. Repeat for all debug output.',
    ),
  ] = 0,
  shutdown_timeout: Annotated[
    float,
    typer.Option(
      '--shutdown-timeout',
      help='Seconds to wait for gateway/manager to exit before killing them.',
    ),
  ] = 15.0,
):
  """Start gateway + manager."""
  logging.basicConfig(level=logging.WARNING, format=_FMT, datefmt=_DATEFMT)
  logging.getLogger(_DIAGNOSTICS_LOGGER).setLevel(logging.INFO)
  load_dotenv(config.parent / '.env')

  from tribulnation.engine.config import EngineConfig

  cfg = EngineConfig.load(config)
  apply_log_levels(cfg)
  configured_loop(cfg)
  sock = socket or cfg.daemon.socket
  try:
    ensure_socket_free(sock)
  except GatewaySocketInUse as exc:
    typer.echo(f'Error: {exc}', err=True)
    raise typer.Exit(1) from exc
  mgr_host = host or cfg.daemon.host
  mgr_port = str(port or cfg.daemon.port)
  config_str = str(config)

  engine = engine_command()
  v_flags = ['-v'] * verbose

  gateway_cmd = [
    *engine,
    'gateway',
    '--socket',
    sock,
    '--config',
    config_str,
    *v_flags,
  ]
  manager_cmd = [
    *engine,
    'manager',
    '--host',
    mgr_host,
    '--port',
    mgr_port,
    '--socket',
    sock,
    '--config',
    config_str,
    *([] if workers is None else ['--workers', str(workers)]),
    *v_flags,
  ]

  if detach:
    pid = _fork_background(log)
    if pid:
      PIDFILE.write_text(str(pid))
      typer.echo(f'Started (pid {pid})  log → {log}')
      raise typer.Exit(0)

  code = run_configured(
    lambda: _run(gateway_cmd, manager_cmd, shutdown_timeout=shutdown_timeout), cfg
  )
  if code:
    raise typer.Exit(code)


def _fork_background(log: Path) -> int:
  """Fork into the background. Returns the child PID in the parent (0 in child)."""
  pid = os.fork()
  if pid:
    return pid
  # Child: detach from terminal and redirect stdio to log file.
  os.setsid()
  log_fd = open(log, 'a')
  devnull = os.open(os.devnull, os.O_RDONLY)
  os.dup2(devnull, 0)
  os.dup2(log_fd.fileno(), 1)
  os.dup2(log_fd.fileno(), 2)
  os.close(devnull)
  return 0


async def _run(
  gateway_cmd: list[str],
  manager_cmd: list[str],
  *,
  shutdown_timeout: float = 15.0,
) -> int:
  """Run gateway + manager, stopping the manager before the gateway (docs: concepts/workers.md#the-gateway).

  Children get their own process groups, so a terminal Ctrl-C reaches only this
  launcher, which then stops them in order.
  """
  from tribulnation.engine.event_loop import own_process_group

  PIPE = asyncio.subprocess.PIPE
  STDOUT = asyncio.subprocess.STDOUT
  group = own_process_group()

  gateway_proc = await asyncio.create_subprocess_exec(
    *gateway_cmd, stdout=PIPE, stderr=STDOUT, **group
  )
  try:
    manager_proc = await asyncio.create_subprocess_exec(
      *manager_cmd, stdout=PIPE, stderr=STDOUT, **group
    )
  except BaseException:
    await _stop(gateway_proc, timeout=shutdown_timeout)
    raise

  # Shutdown order: task cleanup in the manager may need the gateway.
  children = [manager_proc, gateway_proc]
  loop = asyncio.get_running_loop()
  shutdown_requested = asyncio.Event()

  def _forward_signal() -> None:
    if shutdown_requested.is_set():
      for proc in children:
        _kill(proc)
    else:
      shutdown_requested.set()

  installed_handlers: list[signal.Signals] = []
  for sig in (signal.SIGTERM, signal.SIGINT):
    try:
      loop.add_signal_handler(sig, _forward_signal)
      installed_handlers.append(sig)
    except (NotImplementedError, RuntimeError):
      pass

  async def relay(proc: asyncio.subprocess.Process, prefix: str) -> None:
    assert proc.stdout is not None
    async for line in proc.stdout:
      print(f'{prefix} {line.decode(errors="replace").rstrip()}', flush=True)

  relays = {
    gateway_proc: asyncio.create_task(relay(gateway_proc, _PREFIX_GATEWAY)),
    manager_proc: asyncio.create_task(relay(manager_proc, _PREFIX_MANAGER)),
  }
  wait_tasks = {
    asyncio.create_task(_gone(gateway_proc, relays[gateway_proc])): 'gateway',
    asyncio.create_task(_gone(manager_proc, relays[manager_proc])): 'manager',
  }
  shutdown_task = asyncio.create_task(shutdown_requested.wait())

  try:
    done, pending = await asyncio.wait(
      [*wait_tasks, shutdown_task], return_when=asyncio.FIRST_COMPLETED
    )
    if shutdown_task in done:
      forced = await _stop_in_order(children, relays, timeout=shutdown_timeout)
      return 1 if forced else 0

    exited = [task for task in done if task in wait_tasks]
    for task in exited:
      name = wait_tasks[task]
      code = task.result()
      logging.getLogger(__name__).warning('%s process exited with code %s', name, code)

    forced = await _stop_in_order(children, relays, timeout=shutdown_timeout)
    return 1 if forced else _unexpected_exit_code(exited)
  finally:
    for task in wait_tasks:
      if not task.done():
        task.cancel()
    if not shutdown_task.done():
      shutdown_task.cancel()
    await asyncio.gather(*wait_tasks, shutdown_task, return_exceptions=True)
    await asyncio.gather(*relays.values(), return_exceptions=True)
    for sig in installed_handlers:
      loop.remove_signal_handler(sig)
    PIDFILE.unlink(missing_ok=True)


def _unexpected_exit_code(tasks: Sequence[asyncio.Future[int | bool]]) -> int:
  """Exit code after a child exited on its own: its failure code, else 1."""
  for task in tasks:
    code = task.result()
    if code:
      return int(code)
  return 1


async def _gone(
  proc: asyncio.subprocess.Process, relay: asyncio.Task[None] | None = None
) -> int:
  """Wait until `proc` exited and its output `relay` reached EOF; its exit code.

  The output pipe stays open while a descendant holds it: the manager's workers
  inherit its stdout, so the manager is gone only once they exited too, and the
  gateway they may still need is stopped after them. The stdlib loop's
  `Process.wait()` already waits for the pipes; uvloop's returns at exit.
  """
  code = await proc.wait()
  if relay is not None:
    await asyncio.wait([relay])
  return code


async def _stop_in_order(
  children: Sequence[asyncio.subprocess.Process],
  relays: Mapping[asyncio.subprocess.Process, asyncio.Task[None]] | None = None,
  *,
  timeout: float,
) -> bool:
  """Stop `children` one after another, each bounded by `timeout`.

  Args:
    children: The processes, in stopping order.
    relays: The output relay of each child, if any (see `_gone`).
    timeout: Seconds to wait for each child before killing it.

  Returns:
    Whether any child had to be killed.
  """
  relays = relays or {}
  forced = False
  for proc in children:
    forced = await _stop(proc, relays.get(proc), timeout=timeout) or forced
  return forced


async def _stop(
  proc: asyncio.subprocess.Process,
  relay: asyncio.Task[None] | None = None,
  *,
  timeout: float,
) -> bool:
  """SIGTERM `proc` and wait until it's gone (`_gone`), killing it after `timeout` seconds.

  Returns:
    Whether the process had to be killed.
  """
  _terminate(proc)
  try:
    await asyncio.wait_for(_gone(proc, relay), timeout=timeout)
    return False
  except asyncio.TimeoutError:
    _kill(proc)
    await _gone(proc, relay)
    return True


def _terminate(proc: asyncio.subprocess.Process) -> None:
  """Send SIGTERM unless the process already exited."""
  if proc.returncode is not None:
    return
  try:
    proc.send_signal(signal.SIGTERM)
  except ProcessLookupError:
    pass


def _kill(proc: asyncio.subprocess.Process) -> None:
  """Send SIGKILL unless the process already exited."""
  if proc.returncode is not None:
    return
  try:
    proc.kill()
  except ProcessLookupError:
    pass
