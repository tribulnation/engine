from pathlib import Path
import importlib

dev_cli = importlib.import_module('tribulnation.engine.cli.dev')


def test_detect_diagnostic_targets_from_engine_toml(tmp_path, monkeypatch) -> None:
  monkeypatch.chdir(tmp_path)
  Path('engine.toml').write_text(
    '[daemon]\n'
    'host = "0.0.0.0"\n'
    'port = 49123\n'
    'socket = "/tmp/profile-gateway.sock"\n'
  )

  targets = dev_cli.detect_diagnostic_targets()

  assert targets is not None
  assert targets.manager_url == 'http://127.0.0.1:49123/api/debug/memory'
  assert targets.gateway_socket == Path('/tmp/profile-gateway.sock')


def test_profile_header_includes_diagnostic_columns() -> None:
  header = dev_cli.profile_header(db=True, diagnostics=True)

  assert 'db' in header
  assert 'mgr_rss' in header
  assert 'gw_markets' in header


def test_profile_line_formats_debug_diagnostics() -> None:
  line = dev_cli.profile_line(
    cpu=0.5,
    rss=1024,
    vms=2048,
    threads=3,
    fds=4,
    procs=2,
    db=4096,
    diagnostics=dev_cli.DebugDiagnostics(
      manager={
        'rss': 1024 * 1024,
        'asyncio_tasks': 12,
        'fds': 8,
        'manager': {'log_queue': 5, 'dropped_logs': 1},
      },
      gateway={
        'rss': 2 * 1024 * 1024,
        'asyncio_tasks': 9,
        'fds': 6,
        'gateway': {'markets': 3},
      },
    ),
  )

  assert 'rss=   1.0KiB' in line
  assert 'mgr_rss=   1.0MiB' in line
  assert 'gw_rss=   2.0MiB' in line
  assert 'mgr_tasks=  12' in line
  assert 'gw_markets=   3' in line


def test_profile_line_formats_missing_debug_diagnostics() -> None:
  line = dev_cli.profile_line(
    cpu=0,
    rss=0,
    vms=0,
    threads=0,
    fds=0,
    procs=1,
    db=None,
    diagnostics=dev_cli.DebugDiagnostics(manager=None, gateway=None),
  )

  assert 'mgr_rss=        -' in line
  assert 'gw_markets=   -' in line


def test_profile_unit_text_passes_diagnostic_flags() -> None:
  unit = dev_cli.profile_unit_text(
    cwd=Path('/tmp/engine'),
    engine_service='tribulnation-engine',
    interval=3,
    samples=0,
    children=True,
    db=None,
    diagnostics=False,
    diagnostics_timeout=2.5,
  )

  assert '--no-diagnostics' in unit
  assert '--diagnostics-timeout 2.5' in unit
