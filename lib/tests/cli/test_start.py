import asyncio
import importlib
import signal
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import typer

start_cli = importlib.import_module('tribulnation.engine.cli.start')


@dataclass(eq=False)
class FakeProcess:
  """Stand-in for `asyncio.subprocess.Process`, recording signals into `events`."""

  name: str = 'proc'
  exit_on_sigterm: bool = True
  events: list[str] = field(default_factory=list)
  returncode: int | None = None
  signals: list[signal.Signals] = field(default_factory=list)
  killed: bool = False
  shares_stdout: bool = False
  """Whether a descendant (a worker) holds stdout open after this process exits."""

  def __post_init__(self):
    self.done = asyncio.Event()
    self.stdout = asyncio.StreamReader()

  def exit(self, code: int) -> None:
    """Exit with `code`, as if the process ended on its own."""
    self.returncode = code
    self.events.append(f'{self.name} exited')
    if not self.shares_stdout:
      self.stdout.feed_eof()
    self.done.set()

  def descendants_exit(self) -> None:
    """The descendants holding stdout exit, closing it."""
    self.events.append(f'{self.name} descendants exited')
    self.stdout.feed_eof()

  def send_signal(self, sig: signal.Signals) -> None:
    self.signals.append(sig)
    self.events.append(f'{self.name} {sig.name}')
    if self.exit_on_sigterm:
      self.exit(0)

  def kill(self) -> None:
    self.killed = True
    self.events.append(f'{self.name} SIGKILL')
    self.exit(-signal.SIGKILL)

  async def wait(self) -> int:
    await self.done.wait()
    assert self.returncode is not None
    return self.returncode


@pytest.mark.asyncio
async def test_stop_waits_for_graceful_exit() -> None:
  proc = FakeProcess()

  forced = await start_cli._stop(proc, timeout=1)

  assert forced is False
  assert proc.signals == [signal.SIGTERM]
  assert proc.killed is False
  assert proc.returncode == 0


@pytest.mark.asyncio
async def test_stop_kills_after_timeout() -> None:
  proc = FakeProcess(exit_on_sigterm=False)

  forced = await start_cli._stop(proc, timeout=0.01)

  assert forced is True
  assert proc.signals == [signal.SIGTERM]
  assert proc.killed is True
  assert proc.returncode == -signal.SIGKILL


@pytest.mark.asyncio
async def test_stop_in_order_signals_next_only_after_previous_exits() -> None:
  events: list[str] = []
  manager = FakeProcess('manager', exit_on_sigterm=False, events=events)
  gateway = FakeProcess('gateway', events=events)

  stopping = asyncio.create_task(
    start_cli._stop_in_order([manager, gateway], timeout=5)
  )
  await asyncio.sleep(0.01)
  assert events == ['manager SIGTERM']
  manager.exit(0)

  assert await stopping is False
  assert events == [
    'manager SIGTERM',
    'manager exited',
    'gateway SIGTERM',
    'gateway exited',
  ]


@pytest.mark.asyncio
async def test_stop_in_order_kills_hung_manager_then_stops_gateway() -> None:
  events: list[str] = []
  manager = FakeProcess('manager', exit_on_sigterm=False, events=events)
  gateway = FakeProcess('gateway', events=events)

  forced = await start_cli._stop_in_order([manager, gateway], timeout=0.01)

  assert forced is True
  assert events == [
    'manager SIGTERM',
    'manager SIGKILL',
    'manager exited',
    'gateway SIGTERM',
    'gateway exited',
  ]


@pytest.mark.asyncio
async def test_stop_in_order_waits_for_killed_managers_workers_before_gateway() -> None:
  events: list[str] = []
  manager = FakeProcess(
    'manager', exit_on_sigterm=False, shares_stdout=True, events=events
  )
  gateway = FakeProcess('gateway', events=events)

  async def relay() -> None:
    async for _ in manager.stdout:
      pass

  relay_task = asyncio.create_task(relay())
  stopping = asyncio.create_task(
    start_cli._stop_in_order([manager, gateway], {manager: relay_task}, timeout=0.01)
  )
  await asyncio.sleep(0.05)
  manager.descendants_exit()

  assert await stopping is True
  assert events == [
    'manager SIGTERM',
    'manager SIGKILL',
    'manager exited',
    'manager descendants exited',
    'gateway SIGTERM',
    'gateway exited',
  ]


def fake_spawner(
  monkeypatch: pytest.MonkeyPatch, procs: list[FakeProcess | BaseException]
) -> list[tuple[str, ...]]:
  """Make `create_subprocess_exec` return (or raise) `procs` in order."""
  calls: list[tuple[str, ...]] = []

  async def create_subprocess_exec(*cmd: str, **kwargs: object) -> FakeProcess:
    calls.append(cmd)
    result = procs.pop(0)
    if isinstance(result, BaseException):
      raise result
    return result

  monkeypatch.setattr(asyncio, 'create_subprocess_exec', create_subprocess_exec)
  return calls


@pytest.mark.asyncio
async def test_run_stops_manager_before_gateway_when_manager_exits(
  monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
  monkeypatch.chdir(tmp_path)
  events: list[str] = []
  gateway = FakeProcess('gateway', events=events)
  manager = FakeProcess('manager', events=events)
  fake_spawner(monkeypatch, [gateway, manager])

  running = asyncio.create_task(start_cli._run(['gw'], ['mgr'], shutdown_timeout=5))
  await asyncio.sleep(0.01)
  manager.exit(3)

  assert await running == 3
  assert events == ['manager exited', 'gateway SIGTERM', 'gateway exited']


@pytest.mark.asyncio
async def test_run_stops_gateway_only_after_dead_managers_workers_exit(
  monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
  monkeypatch.chdir(tmp_path)
  events: list[str] = []
  gateway = FakeProcess('gateway', events=events)
  manager = FakeProcess('manager', shares_stdout=True, events=events)
  fake_spawner(monkeypatch, [gateway, manager])

  running = asyncio.create_task(start_cli._run(['gw'], ['mgr'], shutdown_timeout=5))
  await asyncio.sleep(0.01)
  manager.exit(-signal.SIGKILL)
  await asyncio.sleep(0.05)
  manager.descendants_exit()

  assert await running == -signal.SIGKILL
  assert events == [
    'manager exited',
    'manager descendants exited',
    'gateway SIGTERM',
    'gateway exited',
  ]


@pytest.mark.asyncio
async def test_run_still_stops_manager_when_gateway_dies_first(
  monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
  monkeypatch.chdir(tmp_path)
  events: list[str] = []
  gateway = FakeProcess('gateway', events=events)
  manager = FakeProcess('manager', events=events)
  fake_spawner(monkeypatch, [gateway, manager])

  running = asyncio.create_task(start_cli._run(['gw'], ['mgr'], shutdown_timeout=5))
  await asyncio.sleep(0.01)
  gateway.exit(0)

  assert await running == 1
  assert events == ['gateway exited', 'manager SIGTERM', 'manager exited']


@pytest.mark.asyncio
async def test_run_stops_gateway_when_manager_fails_to_start(
  monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
  monkeypatch.chdir(tmp_path)
  gateway = FakeProcess('gateway')
  calls = fake_spawner(monkeypatch, [gateway, FileNotFoundError('engine')])

  with pytest.raises(FileNotFoundError):
    await start_cli._run(['gw'], ['mgr'], shutdown_timeout=5)

  assert calls == [('gw',), ('mgr',)]
  assert gateway.events == ['gateway SIGTERM', 'gateway exited']


@pytest.mark.asyncio
async def test_unexpected_exit_code_is_nonzero_for_clean_child_exit() -> None:
  task: asyncio.Future[int] = asyncio.Future()
  task.set_result(0)

  assert start_cli._unexpected_exit_code([task]) == 1


@pytest.mark.asyncio
async def test_unexpected_exit_code_returns_child_failure_code() -> None:
  task: asyncio.Future[int] = asyncio.Future()
  task.set_result(7)

  assert start_cli._unexpected_exit_code([task]) == 7


def test_detached_start_refuses_a_missing_loop_before_forking(
  monkeypatch: pytest.MonkeyPatch,
  tmp_path: Path,
  capsys: pytest.CaptureFixture[str],
) -> None:
  """Checked in the foreground: a forked child could only report it to the log."""
  monkeypatch.chdir(tmp_path)
  monkeypatch.setitem(sys.modules, 'uvloop', None)
  forked: list[Path] = []
  monkeypatch.setattr(start_cli, '_fork_background', forked.append)
  config = tmp_path / 'engine.toml'
  config.write_text(f'[daemon]\nloop = "uvloop"\nsocket = "{tmp_path}/gw.sock"\n')

  with pytest.raises(typer.Exit) as exit:
    start_cli.start(config=config, detach=True, log=tmp_path / 'engine.log')

  assert exit.value.exit_code == 1
  assert forked == []
  assert 'needs uvloop' in capsys.readouterr().err
  assert not start_cli.PIDFILE.exists()
