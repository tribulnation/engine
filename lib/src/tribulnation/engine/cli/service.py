"""CLI commands for installing engine as a user systemd service."""

from pathlib import Path
from typing_extensions import Annotated
import shutil
import subprocess
import sys

import typer

from .command import engine_command

service_app = typer.Typer(name='service', help='Manage a user systemd service.')

DEFAULT_NAME = 'tribulnation-engine'


@service_app.command()
def install(
  name: Annotated[
    str, typer.Option('--name', help='Systemd unit name without .service suffix.')
  ] = DEFAULT_NAME,
  cwd: Annotated[
    Path,
    typer.Option(
      '--cwd',
      help='Working directory for engine start.',
      resolve_path=True,
    ),
  ] = Path.cwd(),
  config: Annotated[
    Path, typer.Option('--config', '-c', help='Path to TOML config, relative to cwd.')
  ] = Path('engine.toml'),
  memory: Annotated[
    str | None,
    typer.Option('--memory', help='Optional systemd MemoryMax value, e.g. 2G.'),
  ] = None,
  verbose: Annotated[
    int,
    typer.Option(
      '--verbose',
      '-v',
      count=True,
      help='Increase engine start verbosity. Repeat for debug output.',
    ),
  ] = 0,
  restart_sec: Annotated[
    int, typer.Option('--restart-sec', help='Seconds to wait before restart.')
  ] = 5,
  timeout_stop_sec: Annotated[
    int,
    typer.Option(
      '--timeout-stop-sec',
      help='Seconds systemd waits before force-killing a stuck stop.',
    ),
  ] = 20,
  shutdown_timeout: Annotated[
    float,
    typer.Option(
      '--shutdown-timeout',
      help='Seconds engine start waits for child processes before killing them.',
    ),
  ] = 15.0,
  start: Annotated[
    bool, typer.Option('--start/--no-start', help='Start after installing.')
  ] = True,
  dry_run: Annotated[
    bool, typer.Option('--dry-run', help='Print unit without writing or reloading.')
  ] = False,
) -> None:
  """Install a user-level systemd unit for `tn engine start`."""
  _require_systemd()
  if timeout_stop_sec <= shutdown_timeout:
    raise typer.BadParameter(
      '--timeout-stop-sec must be greater than --shutdown-timeout.'
    )
  unit_name = _unit_name(name)
  unit = _unit_text(
    cwd=cwd,
    config=config,
    memory=memory,
    verbose=verbose,
    restart_sec=restart_sec,
    timeout_stop_sec=timeout_stop_sec,
    shutdown_timeout=shutdown_timeout,
  )

  if dry_run:
    typer.echo(unit)
    return

  path = _unit_path(unit_name)
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(unit)
  typer.echo(f'Wrote {path}')

  _run('systemctl', '--user', 'daemon-reload')
  _run('systemctl', '--user', 'enable', unit_name)
  if start:
    _run('systemctl', '--user', 'restart', unit_name)
  typer.echo(f'Installed {unit_name}')


@service_app.command()
def uninstall(
  name: Annotated[
    str, typer.Option('--name', help='Systemd unit name without .service suffix.')
  ] = DEFAULT_NAME,
) -> None:
  """Disable and remove the user systemd unit."""
  _require_systemd()
  unit_name = _unit_name(name)
  path = _unit_path(unit_name)
  _run('systemctl', '--user', 'disable', '--now', unit_name, check=False)
  if path.exists():
    path.unlink()
    typer.echo(f'Removed {path}')
  _run('systemctl', '--user', 'daemon-reload')


@service_app.command()
def start(
  name: Annotated[
    str, typer.Option('--name', help='Systemd unit name without .service suffix.')
  ] = DEFAULT_NAME,
) -> None:
  """Start the user systemd unit."""
  _systemctl('start', name)


@service_app.command()
def stop(
  name: Annotated[
    str, typer.Option('--name', help='Systemd unit name without .service suffix.')
  ] = DEFAULT_NAME,
) -> None:
  """Stop the user systemd unit."""
  _systemctl('stop', name)


@service_app.command()
def restart(
  name: Annotated[
    str, typer.Option('--name', help='Systemd unit name without .service suffix.')
  ] = DEFAULT_NAME,
) -> None:
  """Restart the user systemd unit."""
  _systemctl('restart', name)


@service_app.command()
def status(
  name: Annotated[
    str, typer.Option('--name', help='Systemd unit name without .service suffix.')
  ] = DEFAULT_NAME,
) -> None:
  """Show user systemd unit status."""
  _systemctl('status', name, check=False)


@service_app.command()
def logs(
  name: Annotated[
    str, typer.Option('--name', help='Systemd unit name without .service suffix.')
  ] = DEFAULT_NAME,
  follow: Annotated[
    bool, typer.Option('--follow', '-f', help='Follow log output.')
  ] = False,
  lines: Annotated[
    int, typer.Option('--lines', '-n', help='Number of journal lines to show.')
  ] = 100,
) -> None:
  """Show logs for the user systemd unit."""
  cmd = [
    'journalctl',
    '--user',
    '-u',
    _unit_name(name),
    '-n',
    str(lines),
    '--no-pager',
  ]
  if follow:
    cmd.append('-f')
  _run(*cmd)


def _systemctl(action: str, name: str, *, check: bool = True) -> None:
  _require_systemd()
  _run('systemctl', '--user', action, _unit_name(name), check=check)


def _unit_text(
  *,
  cwd: Path,
  config: Path,
  memory: str | None,
  verbose: int,
  restart_sec: int,
  timeout_stop_sec: int,
  shutdown_timeout: float,
) -> str:
  cmd = [
    *engine_command(),
    'start',
    '--config',
    str(config),
    '--shutdown-timeout',
    str(shutdown_timeout),
    *(['-v'] * verbose),
  ]
  lines = [
    '[Unit]',
    'Description=Tribulnation Engine',
    '',
    '[Service]',
    f'WorkingDirectory={cwd}',
    f'ExecStart={_quote_args(cmd)}',
    'Restart=always',
    f'RestartSec={restart_sec}',
    'KillSignal=SIGTERM',
    'KillMode=mixed',
    f'TimeoutStopSec={timeout_stop_sec}',
  ]
  if memory:
    lines.append(f'MemoryMax={memory}')
  lines.extend([
    '',
    '[Install]',
    'WantedBy=default.target',
    '',
  ])
  return '\n'.join(lines)


def _unit_name(name: str) -> str:
  return name if name.endswith('.service') else f'{name}.service'


def _unit_path(unit_name: str) -> Path:
  return Path.home() / '.config' / 'systemd' / 'user' / unit_name


def _quote_args(args: list[str]) -> str:
  return ' '.join(_systemd_quote(arg) for arg in args)


def _systemd_quote(value: str) -> str:
  if value and not any(ch.isspace() or ch in '\'"\\' for ch in value):
    return value
  return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _require_systemd() -> None:
  if sys.platform != 'linux':
    raise typer.BadParameter('systemd services are only supported on Linux.')
  if shutil.which('systemctl') is None:
    raise typer.BadParameter('systemctl was not found on PATH.')


def _run(*cmd: str, check: bool = True) -> None:
  try:
    subprocess.run(cmd, check=check)
  except subprocess.CalledProcessError as exc:
    raise typer.Exit(exc.returncode) from exc
