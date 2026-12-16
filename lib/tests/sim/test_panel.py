"""The sim panel's behaviour: pause, book and price controls, fault labels, beliefs, checks and resets."""

from typing_extensions import Any, AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
import ast
import asyncio
import inspect

import pytest

from tribulnation.engine import BaseParams, Process, State
from tribulnation.engine.runtime import Key, Runtime
from tribulnation.engine.sim import Fault, SimMarkets, market, streams, venue
from tribulnation.engine.sim.config import ChecksConfig
from tribulnation.engine.sim.events import Controlled, Fill
from tribulnation.engine.sim.faults import METHODS
from tribulnation.engine.sim.panel import SimPanel

from sim_helpers import config

M, B = 'a:perp:BTC', 'b:perp:BTC'


class Believer(Process[BaseParams], name='believer'):
  """Believes whatever the test assigns to its States."""

  ready = State[bool](True)
  position = State[Decimal | None](None)
  orders = State[list[dict[str, Any]]]([])

  async def run(self):
    await asyncio.Event().wait()


@asynccontextmanager
async def running(
  checks: ChecksConfig | None = None, *, volatility: str = '0'
) -> AsyncIterator[tuple[SimMarkets, Runtime, SimPanel]]:
  """Accounts `a` and `b` on BTC, a runtime and an entered panel."""
  async with SimMarkets(config(volatility=volatility)) as sim:
    async with Runtime(sim) as runtime:
      panel = SimPanel(sim, runtime, checks=checks or ChecksConfig(), source='test')
      async with panel:
        yield sim, runtime, panel


def controls(sim: SimMarkets) -> list[Controlled]:
  """The controls in the event log."""
  return [e for e in sim.events if isinstance(e, Controlled)]


@pytest.mark.asyncio
async def test_pause_freezes_prices_and_crossing_but_books_go_out(
  monkeypatch: pytest.MonkeyPatch,
):
  """While paused the mid stays and a resting bid at the touch doesn't fill, yet books are published; a manual move fills it."""
  async with running(volatility='0.01') as (sim, _, panel):
    bid = sim.engine.book(M).bids[0].price
    sim.engine.place(M, {'type': 'LIMIT', 'qty': Decimal('0.01'), 'price': bid})
    assert panel.pause(True, actor='test') == {'paused': True}
    published: list[None] = []
    publish = sim.publish
    monkeypatch.setattr(sim, 'publish', lambda: (published.append(None), publish()))
    mid = sim.prices['BTC'].mid
    await asyncio.sleep(0.2)
    assert sim.prices['BTC'].mid == mid
    assert len(sim.resting(M)) == 1
    assert len(published) >= 3
    panel.move_mid('BTC', Decimal('-0.01'), actor='test')
    assert sim.resting(M) == []
    assert any(isinstance(e, Fill) and e.maker for e in sim.events)
    panel.pause(False, actor='test')
    await asyncio.sleep(0.1)
    assert sim.prices['BTC'].mid != mid * Decimal('0.99')
    assert [c.action for c in controls(sim)] == ['pause', 'move_mid', 'resume']


@pytest.mark.asyncio
async def test_set_book_widens_the_crowd_and_refuses_bad_changes():
  """`set_book` regenerates with the new half spread; unknown fields and invalid values change nothing."""
  async with running() as (sim, _, panel):
    data = panel.set_book(M, {'half_spread': Decimal('0.001')}, actor='test')
    assert data['book']['half_spread'] == Decimal('0.001')
    spread = data['asks'][0]['price'] - data['bids'][0]['price']
    assert spread >= Decimal('119')
    assert controls(sim)[-1].detail == 'half_spread 0.0001 → 0.001'
    with pytest.raises(ValueError, match='tick_size'):
      panel.set_book(M, {'tick_size': Decimal(1)}, actor='test')
    with pytest.raises(ValueError):
      panel.set_book(M, {'levels': 0}, actor='test')
    with pytest.raises(KeyError):
      panel.set_book('nope', {'levels': 3}, actor='test')
    assert sim.engine.markets[M].config.levels == 5
    panel.set_book(B, {'basis': Decimal('0.01')}, actor='test')
    assert sim.engine.markets[B].basis == Decimal('0.01')
    assert sim.mid(B) == Decimal('60600')


@pytest.mark.asyncio
async def test_move_mid_and_volatility():
  """A move is relative and logged with its change; volatility applies to the walk."""
  async with running() as (sim, _, panel):
    asset = panel.move_mid('BTC', Decimal('0.01'), actor='ui')
    assert asset['mid'] == Decimal('60600')
    assert sim.mid(M) == Decimal('60600')
    last = controls(sim)[-1]
    assert (last.action, last.target, last.actor) == ('move_mid', 'BTC', 'ui')
    assert last.detail == 'BTC 60000 → 60600 (+1%)'
    assert panel.set_mid('BTC', Decimal('59400'), actor='ui')['mid'] == Decimal('59400')
    assert controls(sim)[-1].detail == 'BTC 60600 → 59400 (-1.9802%)'
    asset = panel.set_volatility('BTC', Decimal('0.002'), actor='ui')
    assert asset['volatility'] == sim.prices['BTC'].volatility == Decimal('0.002')
    with pytest.raises(KeyError):
      panel.move_mid('ETH', Decimal('0.01'), actor='ui')


@pytest.mark.asyncio
async def test_faults_with_labels_and_validation():
  """Panel faults carry their label until removed; bad scopes and methods are refused."""
  async with running() as (sim, _, panel):
    added = panel.add_fault(
      Fault(kind='stall', market=M, stream='depth', seconds=3),
      label=f'preset:depth stall:{M}',
      actor='ui',
    )
    assert added['label'] == f'preset:depth stall:{M}'
    assert added['fault']['kind'] == 'stall' and added['live']
    assert [f['label'] for f in panel.faults()] == [f'preset:depth stall:{M}']
    for bad, message in [
      (Fault(kind='outage', account='zz'), 'unknown account'),
      (Fault(kind='outage', market='zz:perp:BTC'), 'unknown market'),
      (Fault(kind='outage', account='b', market=M), 'not of account'),
      (Fault(kind='reject', method='place_everything'), 'unknown method'),
    ]:
      with pytest.raises(ValueError, match=message):
        panel.add_fault(bad, actor='ui')
    panel.remove_fault(added['id'], actor='ui')
    panel.remove_fault(999, actor='ui')
    assert panel.faults() == [] and panel.labels == {}
    panel.add_fault(Fault(kind='outage', account='a'), actor='ui')
    panel.clear_faults(actor='ui')
    assert sim.faults.rules == {}
    assert [c.action for c in controls(sim)] == [
      'fault_add',
      'fault_remove',
      'fault_add',
      'faults_clear',
    ]


@pytest.mark.asyncio
async def test_disagreeing_belief_beyond_track_within_is_one_violation():
  """A task named after a market whose position differs for longer than `track_within` fails `beliefs_track` once."""
  checks = ChecksConfig(track_within=0.2, interval=10)
  async with running(checks) as (sim, runtime, panel):
    await runtime.start(Believer, M)
    task = runtime.tasks[Key('believer', M)]
    async with asyncio.timeout(2):
      while task.status != 'running':
        await asyncio.sleep(0.01)
    assert task.attempt is not None
    cells = task.attempt.cells
    cells['position'].assign(Decimal('0.1'))
    cells['orders'].assign([{'id': 'x', 'side': 1, 'price': '1', 'qty': '1'}])
    first = panel.state()['beliefs']
    assert first[0]['task'] == f'believer/{M}'
    assert (first[0]['position_agrees'], first[0]['orders_agree']) == (False, False)
    assert first[0]['unknown'] == ['x'] and first[0]['missing'] == []
    await asyncio.sleep(0.3)
    track = check(panel.invariants.evaluate(), 'beliefs_track')
    assert track['status'] == 'fail' and track['count'] == 1
    assert track['violations'][0].startswith(
      f'believer/{M}: position 0.1, venue 0; orders: 0 missing, 1 unknown for 0.'
    )
    cells['position'].assign(Decimal(0))
    cells['orders'].assign([])
    agreed = panel.state()['beliefs'][0]
    assert agreed['position_agrees'] and agreed['orders_agree']
    assert agreed['disagreeing_for'] is None
    await asyncio.sleep(0.3)
    assert check(panel.invariants.evaluate(), 'beliefs_track')['count'] == 1
    cells['ready'].assign(False)
    skipped = panel.state()['beliefs'][0]
    assert skipped['position_agrees'] is None and skipped['orders_agree'] is None


@pytest.mark.asyncio
async def test_reset_windows_the_checks():
  """A self-trade fails `no_self_trades` until a reset; the reset is logged and starts the window after it."""
  async with running(ChecksConfig(interval=10)) as (sim, _, panel):
    ask = sim.engine.book(M).asks[0].price
    sim.engine.place(M, {'type': 'LIMIT', 'qty': Decimal('-0.01'), 'price': ask})
    sim.engine.place(M, {'type': 'MARKET', 'qty': Decimal('0.01'), 'price': ask})
    before = check(panel.invariants.evaluate(), 'no_self_trades')
    assert (before['status'], before['count']) == ('fail', 1)
    assert before['first_failed_at'] is not None
    data = await panel.reset(actor='ui')
    after = check(data, 'no_self_trades')
    assert (after['status'], after['count'], after['first_failed_at']) == (
      'pass',
      0,
      None,
    )
    assert data['since'] > 0
    assert check(data, 'within_limits')['status'] == 'off'
    assert list(data['config']['groups']) == ['BTC']
    assert data['config']['groups']['BTC']['tolerance'] == Decimal('0.001')
    assert controls(sim)[-1].action == 'checks_reset'
    limited = ChecksConfig(limits={M: (Decimal(1), Decimal(1))})
    assert check(await panel.reset(limited, actor='ui'), 'within_limits')['status'] == (
      'pass'
    )
    with pytest.raises(ValueError, match='unknown markets'):
      await panel.reset(
        ChecksConfig(limits={'zz': (Decimal(1), Decimal(1))}), actor='ui'
      )


def check(data: Any, name: str) -> Any:
  """The check `name` of a `ChecksData`."""
  return next(c for c in data['checks'] if c['name'] == name)


def test_methods_lists_every_method_the_venue_passes():
  """`METHODS` is exactly the `method` names of the market, venue and stream code."""
  found: set[str] = set()
  for module in (market, venue, streams):
    for node in ast.walk(ast.parse(inspect.getsource(module))):
      if isinstance(node, ast.Call):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else None
        first = node.args[0] if node.args else None
        if name == 'call' and isinstance(first, ast.Constant):
          found.add(str(first.value))
        for keyword in node.keywords:
          if keyword.arg == 'method' and isinstance(keyword.value, ast.Constant):
            found.add(str(keyword.value.value))
  found |= {'depth_stream', 'trades_stream'}
  assert found == set(METHODS)
