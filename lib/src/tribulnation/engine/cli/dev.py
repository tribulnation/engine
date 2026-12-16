from argparse import Namespace
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, strftime
from typing_extensions import Annotated, Any, Literal
import asyncio
import os
import shutil
import subprocess
import sys
import tomllib

import aiohttp

from .command import engine_command
import httpx
import typer

dev_app = typer.Typer(name='dev', help='Development and diagnostics utilities.')

CLK_TCK = os.sysconf(os.sysconf_names['SC_CLK_TCK'])
PAGE_SIZE = os.sysconf(os.sysconf_names['SC_PAGE_SIZE'])
DEFAULT_PROFILE_SERVICE = 'tribulnation-engine-profile'
DEFAULT_ENGINE_SERVICE = 'tribulnation-engine'

ProfileServiceAction = Literal[
  'install', 'uninstall', 'start', 'stop', 'restart', 'status', 'logs'
]


@dataclass
class DiagnosticTargets:
  manager_url: str | None
  gateway_socket: Path | None


@dataclass
class DebugDiagnostics:
  manager: dict[str, Any] | None
  gateway: dict[str, Any] | None


@dataclass
class ProcSample:
  pid: int
  utime: int
  stime: int
  rss: int
  vms: int
  threads: int
  fds: int

  @property
  def cpu_ticks(self) -> int:
    return self.utime + self.stime


@dev_app.command('profile')
def profile(
  pid: Annotated[
    int | None, typer.Option('--pid', help='PID to track. Auto-detected if omitted.')
  ] = None,
  interval: Annotated[
    float, typer.Option('--interval', '-i', help='Sample interval in seconds.')
  ] = 5.0,
  samples: Annotated[
    int, typer.Option('--samples', '-n', help='Number of samples; 0 means forever.')
  ] = 0,
  children: Annotated[
    bool,
    typer.Option('--children/--no-children', help='Include descendants in totals.'),
  ] = True,
  db: Annotated[
    Path | None,
    typer.Option(
      '--db', help='Optional SQLite DB path; includes DB, WAL, and SHM size.'
    ),
  ] = None,
  service: Annotated[
    ProfileServiceAction | None,
    typer.Option('--service', help='Manage a background profile systemd user service.'),
  ] = None,
  name: Annotated[
    str,
    typer.Option('--name', help='Profile systemd unit name without .service suffix.'),
  ] = DEFAULT_PROFILE_SERVICE,
  engine_service: Annotated[
    str,
    typer.Option('--engine-service', help='Engine unit name used for After=/PartOf=.'),
  ] = DEFAULT_ENGINE_SERVICE,
  cwd: Annotated[
    Path,
    typer.Option(
      '--cwd', help='Working directory for the profile service.', resolve_path=True
    ),
  ] = Path.cwd(),
  start: Annotated[
    bool,
    typer.Option('--start/--no-start', help='Start after installing the service.'),
  ] = True,
  dry_run: Annotated[
    bool, typer.Option('--dry-run', help='Print service unit without writing it.')
  ] = False,
  follow: Annotated[
    bool, typer.Option('--follow', '-f', help='Follow service logs.')
  ] = False,
  lines: Annotated[
    int, typer.Option('--lines', '-n', help='Number of service log lines to show.')
  ] = 100,
  diagnostics: Annotated[
    bool,
    typer.Option(
      '--diagnostics/--no-diagnostics',
      help='Poll manager and gateway /debug/memory endpoints.',
    ),
  ] = True,
  diagnostics_timeout: Annotated[
    float,
    typer.Option(
      '--diagnostics-timeout', help='Seconds to wait for each debug endpoint.'
    ),
  ] = 1.0,
) -> None:
  """Sample CPU, memory, threads, and file descriptors for an engine process."""
  if service is not None:
    profile_service(
      service,
      name=name,
      engine_service=engine_service,
      cwd=cwd,
      interval=interval,
      samples=samples,
      children=children,
      db=db,
      start=start,
      dry_run=dry_run,
      follow=follow,
      lines=lines,
      diagnostics=diagnostics,
      diagnostics_timeout=diagnostics_timeout,
    )
    return

  resolved_pid = pid or detect_engine_pid()
  if resolved_pid is None:
    raise typer.BadParameter(
      'Could not detect a running `tn engine start` process. Pass --pid explicitly.'
    )
  resolved_db = db or detect_engine_db()
  targets = detect_diagnostic_targets() if diagnostics else None

  asyncio.run(
    run_profile(
      Namespace(
        pid=resolved_pid,
        interval=interval,
        samples=samples,
        children=children,
        db=resolved_db,
        diagnostics=diagnostics,
        diagnostics_timeout=diagnostics_timeout,
        diagnostic_targets=targets,
      )
    )
  )


def profile_service(
  action: ProfileServiceAction,
  *,
  name: str,
  engine_service: str,
  cwd: Path,
  interval: float,
  samples: int,
  children: bool,
  db: Path | None,
  start: bool,
  dry_run: bool,
  follow: bool,
  lines: int,
  diagnostics: bool,
  diagnostics_timeout: float,
) -> None:
  _require_systemd()
  unit_name = _unit_name(name)
  match action:
    case 'install':
      unit = profile_unit_text(
        cwd=cwd,
        engine_service=engine_service,
        interval=interval,
        samples=samples,
        children=children,
        db=db,
        diagnostics=diagnostics,
        diagnostics_timeout=diagnostics_timeout,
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
    case 'uninstall':
      path = _unit_path(unit_name)
      _run('systemctl', '--user', 'disable', '--now', unit_name, check=False)
      if path.exists():
        path.unlink()
        typer.echo(f'Removed {path}')
      _run('systemctl', '--user', 'daemon-reload')
    case 'start' | 'stop' | 'restart' | 'status':
      _run('systemctl', '--user', action, unit_name, check=action != 'status')
    case 'logs':
      cmd = [
        'journalctl',
        '--user',
        '-u',
        unit_name,
        '-n',
        str(lines),
        '--no-pager',
      ]
      if follow:
        cmd.append('-f')
      _run(*cmd)


def profile_unit_text(
  *,
  cwd: Path,
  engine_service: str,
  interval: float,
  samples: int,
  children: bool,
  db: Path | None,
  diagnostics: bool = True,
  diagnostics_timeout: float = 1.0,
) -> str:
  cmd = [
    *engine_command(),
    'dev',
    'profile',
    '--interval',
    str(interval),
    '--samples',
    str(samples),
  ]
  cmd.append('--children' if children else '--no-children')
  if db is not None:
    cmd.extend(['--db', str(db)])
  if not diagnostics:
    cmd.append('--no-diagnostics')
  if diagnostics_timeout != 1.0:
    cmd.extend(['--diagnostics-timeout', str(diagnostics_timeout)])
  engine_unit = _unit_name(engine_service)
  return '\n'.join([
    '[Unit]',
    'Description=Tribulnation Engine Profile',
    f'After={engine_unit}',
    f'PartOf={engine_unit}',
    '',
    '[Service]',
    f'WorkingDirectory={cwd}',
    f'ExecStart={_quote_args(cmd)}',
    'Restart=always',
    'RestartSec=5',
    '',
    '[Install]',
    'WantedBy=default.target',
    '',
  ])


async def run_profile(args: Namespace) -> None:
  prev_time = monotonic()
  prev = sample_tree(args.pid, args.children)
  if not prev:
    raise typer.BadParameter(f'Process {args.pid} does not exist or is not readable.')

  print_header(
    args.children,
    args.db is not None,
    bool(args.diagnostics and args.diagnostic_targets is not None),
  )

  warned_manager = False
  warned_gateway = False
  count = 0
  while args.samples <= 0 or count < args.samples:
    await asyncio.sleep(args.interval)
    now = monotonic()
    cur = sample_tree(args.pid, args.children)
    if not cur:
      print(f'{strftime("%H:%M:%S")} pid={args.pid} exited', flush=True)
      return

    diagnostics = None
    if args.diagnostics and args.diagnostic_targets is not None:
      diagnostics = await fetch_debug_diagnostics(
        args.diagnostic_targets, timeout=args.diagnostics_timeout
      )
      if diagnostics.manager is None and not warned_manager:
        typer.echo('manager diagnostics unavailable', err=True)
        warned_manager = True
      if diagnostics.gateway is None and not warned_gateway:
        typer.echo('gateway diagnostics unavailable', err=True)
        warned_gateway = True

    elapsed = now - prev_time
    cpu = cpu_cores(prev, cur, elapsed)
    rss = sum(p.rss for p in cur.values())
    vms = sum(p.vms for p in cur.values())
    threads = sum(p.threads for p in cur.values())
    fds = sum(p.fds for p in cur.values())
    db = db_size(args.db) if args.db is not None else None
    print(
      profile_line(
        cpu=cpu,
        rss=rss,
        vms=vms,
        threads=threads,
        fds=fds,
        procs=len(cur),
        db=db,
        diagnostics=diagnostics,
      ),
      flush=True,
    )

    prev = cur
    prev_time = now
    count += 1


def detect_engine_pid() -> int | None:
  from tribulnation.engine.cli.start import PIDFILE

  if PIDFILE.exists():
    try:
      pid = int(PIDFILE.read_text().strip())
    except ValueError:
      pid = None
    if (
      pid is not None and sample_proc(pid) is not None and looks_like_engine_start(pid)
    ):
      return pid

  matches = sorted(pid for pid in proc_pids() if looks_like_engine_start(pid))
  if len(matches) == 1:
    return matches[0]
  return None


def detect_engine_db() -> Path | None:
  config = Path('engine.toml')
  if not config.exists():
    return None

  with open(config, 'rb') as f:
    data = tomllib.load(f)
  daemon = data.get('daemon')
  db = daemon.get('db') if isinstance(daemon, dict) else None
  if not isinstance(db, str):
    db = 'engine.db'
  return (config.parent / db).resolve()


def detect_diagnostic_targets() -> DiagnosticTargets | None:
  config = Path('engine.toml')
  if not config.exists():
    return None

  with open(config, 'rb') as f:
    data = tomllib.load(f)
  daemon = data.get('daemon')
  if not isinstance(daemon, dict):
    daemon = {}

  host = str(daemon.get('host') or 'localhost')
  port = int(daemon.get('port') or 3121)
  socket = daemon.get('socket') or '/tmp/engine-gateway.sock'
  return DiagnosticTargets(
    manager_url=f'http://{diagnostic_host(host)}:{port}/api/debug/memory',
    gateway_socket=Path(str(socket)),
  )


def diagnostic_host(host: str) -> str:
  if host in {'0.0.0.0', '::'}:
    return '127.0.0.1'
  return host


async def fetch_debug_diagnostics(
  targets: DiagnosticTargets, *, timeout: float
) -> DebugDiagnostics:
  manager, gateway = await asyncio.gather(
    fetch_manager_diagnostics(targets.manager_url, timeout=timeout),
    fetch_gateway_diagnostics(targets.gateway_socket, timeout=timeout),
  )
  return DebugDiagnostics(manager=manager, gateway=gateway)


async def fetch_manager_diagnostics(
  url: str | None, *, timeout: float
) -> dict[str, Any] | None:
  if url is None:
    return None
  try:
    async with httpx.AsyncClient(timeout=timeout) as client:
      response = await client.get(url)
      response.raise_for_status()
      data = response.json()
  except Exception:
    return None
  return data if isinstance(data, dict) else None


async def fetch_gateway_diagnostics(
  socket: Path | None, *, timeout: float
) -> dict[str, Any] | None:
  if socket is None:
    return None
  try:
    client_timeout = aiohttp.ClientTimeout(total=timeout)
    connector = aiohttp.UnixConnector(path=str(socket))
    async with aiohttp.ClientSession(
      connector=connector, timeout=client_timeout
    ) as session:
      async with session.get('http://engine/debug/memory') as response:
        if response.status >= 400:
          return None
        data = await response.json()
  except Exception:
    return None
  return data if isinstance(data, dict) else None


def proc_pids() -> list[int]:
  pids = []
  for proc in Path('/proc').glob('[0-9]*'):
    try:
      pids.append(int(proc.name))
    except ValueError:
      continue
  return pids


def looks_like_engine_start(pid: int) -> bool:
  cmdline = proc_cmdline(pid)
  if not cmdline:
    return False

  for i, arg in enumerate(cmdline):
    if arg != 'start':
      continue
    if i == 0:
      continue
    prev = Path(cmdline[i - 1]).name
    if prev == 'engine' or prev == 'tribulnation.engine.cli':
      return True
  return False


def proc_cmdline(pid: int) -> list[str]:
  try:
    raw = (Path('/proc') / str(pid) / 'cmdline').read_bytes()
  except (FileNotFoundError, ProcessLookupError, PermissionError):
    return []
  return [part.decode(errors='replace') for part in raw.split(b'\0') if part]


def print_header(children: bool, db: bool, diagnostics: bool = False) -> None:
  scope = 'process tree' if children else 'process'
  print(f'# tracking {scope}; cpu is cores used over each interval', flush=True)
  print(profile_header(db=db, diagnostics=diagnostics), flush=True)


def profile_header(*, db: bool, diagnostics: bool) -> str:
  header = '# time     cpu       rss       vms threads  fds procs'
  if db:
    header += '        db'
  if diagnostics:
    header += (
      '   mgr_rss    gw_rss mgr_tasks  gw_tasks mgr_fds gw_fds '
      'mgr_logq mgr_drop gw_markets'
    )
  return header


def profile_line(
  *,
  cpu: float,
  rss: int,
  vms: int,
  threads: int,
  fds: int,
  procs: int,
  db: int | None,
  diagnostics: DebugDiagnostics | None,
) -> str:
  line = (
    f'{strftime("%H:%M:%S")} '
    f'cpu={cpu:5.2f} '
    f'rss={fmt_bytes(rss):>9} '
    f'vms={fmt_bytes(vms):>9} '
    f'threads={threads:4d} '
    f'fds={fds:4d} '
    f'procs={procs:3d}'
  )
  if db is not None:
    line += f' db={fmt_bytes(db):>9}'
  if diagnostics is not None:
    line += format_diagnostics(diagnostics)
  return line


def format_diagnostics(diagnostics: DebugDiagnostics) -> str:
  manager_extra = nested(diagnostics.manager, 'manager')
  gateway_extra = nested(diagnostics.gateway, 'gateway')
  return (
    f' mgr_rss={fmt_optional_bytes(value(diagnostics.manager, "rss")):>9}'
    f' gw_rss={fmt_optional_bytes(value(diagnostics.gateway, "rss")):>9}'
    f' mgr_tasks={fmt_optional_int(value(diagnostics.manager, "asyncio_tasks")):>4}'
    f' gw_tasks={fmt_optional_int(value(diagnostics.gateway, "asyncio_tasks")):>4}'
    f' mgr_fds={fmt_optional_int(value(diagnostics.manager, "fds")):>4}'
    f' gw_fds={fmt_optional_int(value(diagnostics.gateway, "fds")):>4}'
    f' mgr_logq={fmt_optional_int(value(manager_extra, "log_queue")):>5}'
    f' mgr_drop={fmt_optional_int(value(manager_extra, "dropped_logs")):>5}'
    f' gw_markets={fmt_optional_int(value(gateway_extra, "markets")):>4}'
  )


def nested(data: dict[str, Any] | None, key: str) -> dict[str, Any] | None:
  value = data.get(key) if data is not None else None
  return value if isinstance(value, dict) else None


def value(data: dict[str, Any] | None, key: str) -> Any:
  return data.get(key) if data is not None else None


def fmt_optional_bytes(value: Any) -> str:
  return fmt_bytes(value) if isinstance(value, int) else '-'


def fmt_optional_int(value: Any) -> str:
  return str(value) if isinstance(value, int) else '-'


def cpu_cores(
  prev: dict[int, ProcSample], cur: dict[int, ProcSample], elapsed: float
) -> float:
  ticks = 0
  for pid, sample in cur.items():
    old = prev.get(pid)
    if old is not None:
      ticks += sample.cpu_ticks - old.cpu_ticks
  return (ticks / CLK_TCK) / elapsed


def db_size(path: Path) -> int:
  return sum(
    file_size(p)
    for p in (
      path,
      path.with_name(path.name + '-wal'),
      path.with_name(path.name + '-shm'),
    )
  )


def file_size(path: Path) -> int:
  try:
    return path.stat().st_size
  except FileNotFoundError:
    return 0


def sample_tree(pid: int, children: bool) -> dict[int, ProcSample]:
  pids = {pid}
  if children:
    pids |= descendants(pid)
  samples = {}
  for proc_pid in pids:
    sample = sample_proc(proc_pid)
    if sample is not None:
      samples[proc_pid] = sample
  return samples


def descendants(pid: int) -> set[int]:
  children_by_parent: dict[int, list[int]] = {}
  for stat in Path('/proc').glob('[0-9]*/stat'):
    try:
      child = int(stat.parent.name)
      parent = stat_ppid(stat.read_text())
    except (FileNotFoundError, ProcessLookupError, ValueError):
      continue
    children_by_parent.setdefault(parent, []).append(child)

  seen: set[int] = set()
  stack = list(children_by_parent.get(pid, []))
  while stack:
    child = stack.pop()
    if child in seen:
      continue
    seen.add(child)
    stack.extend(children_by_parent.get(child, []))
  return seen


def sample_proc(pid: int) -> ProcSample | None:
  root = Path('/proc') / str(pid)
  try:
    stat = (root / 'stat').read_text()
    status = parse_status((root / 'status').read_text())
    fds = len(list((root / 'fd').iterdir()))
  except (FileNotFoundError, ProcessLookupError, PermissionError):
    return None

  parts = stat_fields(stat)
  return ProcSample(
    pid=pid,
    utime=int(parts[12]),
    stime=int(parts[13]),
    rss=int(parts[22]) * PAGE_SIZE,
    vms=int(parts[21]),
    threads=int(status.get('Threads', '0')),
    fds=fds,
  )


def stat_ppid(stat: str) -> int:
  return int(stat_fields(stat)[2])


def stat_fields(stat: str) -> list[str]:
  end = stat.rfind(')')
  return [stat[: end + 1], *stat[end + 2 :].split()]


def parse_status(text: str) -> dict[str, str]:
  data = {}
  for line in text.splitlines():
    key, _, value = line.partition(':')
    data[key] = value.strip().split()[0] if value.strip() else ''
  return data


def _unit_name(name: str) -> str:
  return name if name.endswith('.service') else f'{name}.service'


def _unit_path(unit_name: str) -> Path:
  return Path.home() / '.config' / 'systemd' / 'user' / unit_name


def _quote_args(args: list[str]) -> str:
  return ' '.join(_systemd_quote(arg) for arg in args)


def _systemd_quote(value: str) -> str:
  if value and not any(ch.isspace() or ch in '\'\\"' for ch in value):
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


def fmt_bytes(value: int) -> str:
  units = ('B', 'KiB', 'MiB', 'GiB', 'TiB')
  n = float(value)
  for unit in units:
    if abs(n) < 1024.0 or unit == units[-1]:
      return f'{n:.1f}{unit}'
    n /= 1024.0
  raise AssertionError
