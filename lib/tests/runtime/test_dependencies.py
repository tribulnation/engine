"""Requirements: preconditions, auto-start, readiness, loss and recovery (docs: concepts/requirements.md#what-holds-means)."""

from typing_extensions import Any
import asyncio

import pytest

from tribulnation.engine.process import (
  BaseParams,
  Members,
  DependencyCycle,
  Handle,
  Process,
  RestartPolicy,
  State,
  StopReason,
  UnmetDependency,
)
from tribulnation.engine.runtime import Key, Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

events: list[str] = []
crash = asyncio.Event()


@pytest.fixture(autouse=True)
def reset_events():
  global crash
  events.clear()
  crash = asyncio.Event()


class HedgerParams(BaseParams):
  crash: bool = False


class Hedger(Process[HedgerParams]):
  """Auto-startable: every param has a default."""

  Params = HedgerParams
  restart = RestartPolicy(on='error', delay=0.01)
  connected = State[bool](False)

  @Process.rpc
  async def exposure(self, asset: str) -> str:
    return f'{asset}@{self.connected()}'

  async def run(self):
    events.append('hedger run')
    self.connected.set(True)
    await crash.wait()
    crash.clear()
    raise RuntimeError('crash')

  async def shutdown(self, reason: StopReason):
    events.append(f'hedger shutdown {reason}')


class MakerParams(BaseParams):
  market: str


class Maker(Process[MakerParams]):
  Params = MakerParams

  @Handle.require(Hedger, when=Hedger.connected)
  def hedger(self) -> str:
    return self.params.market

  async def run(self):
    events.append(f'maker run {await self.hedger.call(Hedger.exposure, "SOL")}')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'maker shutdown {reason}')


def status(runtime: Runtime, process: type[Process[Any]], id: str) -> str | None:
  info = runtime.get(process, id)
  return None if info is None else info.status


def disconnect(runtime: Runtime):
  """Make `hedger/sol` stop holding while it keeps running."""
  hedger = runtime.tasks[Key('hedger', 'sol')].attempt
  assert hedger is not None
  hedger.cells['connected'].set(False)


async def test_auto_start_and_rpc(runtime: Runtime, until: Until):
  await runtime.start(Maker, 'm', Maker.Params(market='sol'))
  await until(lambda: 'maker run SOL@True' in events)
  info = runtime.get(Hedger, 'sol')
  assert info is not None and info.status == 'running'
  assert runtime.tasks[Key('hedger', 'sol')].explicit is False


async def test_dependency_loss_waits_and_recovers(runtime: Runtime, until: Until):
  await runtime.start(Hedger, 'sol')
  await runtime.start(Maker, 'm', Maker.Params(market='sol'))
  await until(lambda: 'maker run SOL@True' in events)  # first RPC done
  hedger = runtime.tasks[Key('hedger', 'sol')].attempt
  assert hedger is not None
  # A transient false, immediately undone, still counts as loss.
  hedger.cells['connected'].set(False)
  hedger.cells['connected'].set(True)
  await until(lambda: 'maker shutdown dependency' in events)
  await until(lambda: events.count('maker run SOL@True') == 2)
  info = runtime.get(Maker, 'm')
  assert info is not None and info.attempt == 2


async def test_target_restart_counts_as_loss(runtime: Runtime, until: Until):
  await runtime.start(Hedger, 'sol')
  await runtime.start(Maker, 'm', Maker.Params(market='sol'))
  await until(lambda: 'maker run SOL@True' in events)  # first RPC done
  crash.set()
  await until(lambda: events.count('maker run SOL@True') == 2)
  assert 'maker shutdown dependency' in events
  info = runtime.get(Hedger, 'sol')
  assert info is not None and info.attempt == 2


async def test_stopping_a_waiting_task_skips_cleanup(runtime: Runtime, until: Until):
  await runtime.start(Hedger, 'sol')
  await runtime.start(Maker, 'm', Maker.Params(market='sol'))
  await until(lambda: status(runtime, Maker, 'm') == 'running')
  disconnect(runtime)
  await until(lambda: status(runtime, Maker, 'm') == 'waiting')
  await runtime.stop(Maker, 'm')
  assert status(runtime, Maker, 'm') == 'stopped'
  assert events.count('maker shutdown dependency') == 1
  assert 'maker shutdown requested' not in events


class StrictParams(BaseParams):
  account: str


class Collateral(Process[StrictParams], name='collateral-manager'):
  """Not auto-startable: `account` has no default."""

  ready = State[bool](False)

  async def run(self):
    await asyncio.Event().wait()


class Spender(Process[MakerParams]):
  @Handle.require(Collateral)
  def collateral(self) -> str:
    return 'dydx'

  @Handle.require(Collateral)
  def other(self) -> str:
    return 'hyper'

  async def run(self):
    await asyncio.Event().wait()


async def test_unmet_dependencies_are_all_named(runtime: Runtime):
  with pytest.raises(UnmetDependency) as caught:
    await runtime.start(Spender, 's', MakerParams(market='x'))
  assert caught.value.missing == ['collateral-manager/dydx', 'collateral-manager/hyper']
  assert runtime.get(Spender, 's') is None


class Waiter(Process[MakerParams]):
  @Handle.require(Collateral, when=Collateral.ready)
  def collateral(self) -> str:
    return self.params.market

  async def run(self):
    events.append('waiter run')
    await asyncio.Event().wait()


async def test_start_waits_for_readiness(runtime: Runtime, until: Until):
  await runtime.start(Collateral, 'dydx', StrictParams(account='a'))
  await runtime.start(Waiter, 'w', MakerParams(market='dydx'))
  await asyncio.sleep(0.05)
  assert status(runtime, Waiter, 'w') == 'waiting'
  attempt = runtime.tasks[Key('collateral-manager', 'dydx')].attempt
  assert attempt is not None
  attempt.cells['ready'].set(True)
  await until(lambda: events == ['waiter run'])


async def test_start_times_out_as_error(runtime: Runtime, until: Until):
  await runtime.start(Collateral, 'dydx', StrictParams(account='a'))
  await runtime.start(Waiter, 'w', MakerParams(market='dydx'))
  await until(lambda: status(runtime, Waiter, 'w') == 'error')
  info = runtime.get(Waiter, 'w')
  assert info is not None and info.status == 'error'
  assert info.error is not None and 'collateral-manager/dydx is not ready' in info.error


class Raising(Process[MakerParams]):
  @Handle.require(Hedger, when=lambda h: 1 / 0 > 0)
  def hedger(self) -> str:
    return self.params.market

  async def run(self):
    events.append('raising run')


async def test_raising_predicate_counts_as_not_ready(runtime: Runtime, until: Until):
  logs: list[str] = []
  runtime.events.log_handlers.append(lambda e: logs.append(e.msg))
  await runtime.start(Raising, 'r', MakerParams(market='sol'))
  await until(lambda: status(runtime, Raising, 'r') == 'error')
  assert 'raising run' not in events
  assert any('ZeroDivisionError' in msg for msg in logs)


class LoopParams(BaseParams):
  peer: str = 'b'


class Loop(Process[LoopParams]):
  """`loop/a` requires `loop/b`, which by default requires `loop/b`."""

  async def run(self):
    await asyncio.Event().wait()


def peer(self: Loop) -> str:
  """Key function: the peer named by params."""
  return self.params.peer


# A class can't name itself in its own body, so the self-requirement is added after.
Loop.peer = Handle.require(Loop)(peer)  # type: ignore[attr-defined]
Loop.peer.__set_name__(Loop, 'peer')  # type: ignore[attr-defined]
Loop.members = Members.collect(Loop)


async def test_class_cycles_are_rejected(runtime: Runtime):
  with pytest.raises(DependencyCycle) as caught:
    await runtime.start(Loop, 'a', LoopParams(peer='b'))
  assert caught.value.cycle == ['loop', 'loop']
  assert 'loop' not in runtime.processes


class Shared(Process[BaseParams]):
  async def run(self):
    events.append('shared run')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'shared shutdown {reason}')


class User(Process[BaseParams]):
  restart = RestartPolicy(delay=0.0)

  @Handle.require(Shared)
  def shared(self) -> str:
    return 'one'

  async def run(self):
    events.append('user run')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'user shutdown {reason}')


async def test_unneeded_auto_started_task_stops(runtime: Runtime, until: Until):
  actions: list[str] = []
  runtime.events.control_handlers.append(lambda a: actions.append(str(a)))
  await runtime.start(User, 'u')
  await until(lambda: 'user run' in events)
  await runtime.stop(User, 'u')
  await until(lambda: status(runtime, Shared, 'one') == 'stopped')
  assert actions == [
    'auto-start shared/one by user/u',
    'start user/u by api',
    'stop user/u by api',
    'auto-stop shared/one by runtime',
  ]


async def test_engine_shutdown_stops_dependents_first(until: Until):
  from typing_extensions import cast

  async with Runtime(cast(Any, None)) as runtime:
    await runtime.start(User, 'u')
    await until(lambda: 'user run' in events)
  assert events[-2:] == ['user shutdown shutdown', 'shared shutdown shutdown']


async def test_recovery_wait_times_out_as_error(runtime: Runtime, until: Until):
  await runtime.start(Hedger, 'sol')
  await runtime.start(Maker, 'm', Maker.Params(market='sol'))
  await until(lambda: status(runtime, Maker, 'm') == 'running')
  disconnect(runtime)
  await until(lambda: status(runtime, Maker, 'm') == 'waiting')
  # Maker has no restart policy: the timed-out wait ends it for good.
  await until(lambda: status(runtime, Maker, 'm') == 'error')
  info = runtime.get(Maker, 'm')
  assert info is not None and info.error is not None
  assert 'hedger/sol is not ready' in info.error


class QuickShared(Shared, name='quick-shared'):
  unneeded_grace = 0.05


class SlowShared(Shared, name='slow-shared'):
  unneeded_grace = 60.0


class QuickUser(Process[BaseParams], name='quick-user'):
  @Handle.require(QuickShared)
  def shared(self) -> str:
    return 'one'

  async def run(self):
    events.append('user run')
    await asyncio.Event().wait()


class SlowUser(Process[BaseParams], name='slow-user'):
  @Handle.require(SlowShared)
  def shared(self) -> str:
    return 'one'

  async def run(self):
    events.append('user run')
    await asyncio.Event().wait()


async def test_process_sets_its_own_unneeded_grace(until: Until):
  from typing_extensions import cast

  async with Runtime(cast(Any, None), auto_stop_grace=60) as runtime:
    await runtime.start(QuickUser, 'u')
    await runtime.start(SlowUser, 'u')
    await until(lambda: events.count('user run') == 2)
    await runtime.stop(QuickUser, 'u')
    await runtime.stop(SlowUser, 'u')
    # The runtime default is a minute, but QuickShared asks for 50 ms.
    await until(lambda: status(runtime, QuickShared, 'one') == 'stopped')
    await asyncio.sleep(0.2)
    assert status(runtime, SlowShared, 'one') == 'running'


class Keyed(Process[BaseParams]):
  """A keyed service: one task per account, configured by its id alone."""

  async def run(self):
    events.append(f'serving {self.id}')
    await asyncio.Event().wait()


class KeyedUser(Process[MakerParams]):
  @Handle.require(Keyed)
  def keyed(self) -> str:
    return self.params.market

  async def run(self):
    events.append(f'using {self.keyed.id}')


async def test_tasks_know_their_own_id(runtime: Runtime, until: Until):
  await runtime.start(KeyedUser, 'u', MakerParams(market='dydx'))
  await until(lambda: events == ['serving dydx', 'using dydx'])
