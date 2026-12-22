"""`hedged-maker` on the engine's simulated venue: it rests a quote at the edge net of fees, publishes it, hedges each fill once, also when a position read lags the fill or its hedge, cancels the quote before a hedge and reads no margin while it is in flight, pauses with no quote while a hedge is in flight `RETRY` past `CONFIRM`, stops quoting while the legs are unmatched, stops the task at `max_notional` and cancels its market's orders at start and stop."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
import asyncio
import logging

import pytest

from tribulnation.engine.runtime import StreamUpdate
from tribulnation.engine.sim.events import Cancelled, Placed
from tribulnation.engine.sim.faults import Fault
from tribulnation.engine.sim.harness import simulate
from tribulnation.strategies import hedge
from tribulnation.strategies.hedge import Fill

pytestmark = pytest.mark.asyncio
A, B = 'a:perp:BTC', 'b:perp:BTC'

TOML = """
[engine]
processes = ["tribulnation.strategies.hedged_maker:HedgedMaker"]

[daemon]
db = "{db}"

[[tasks]]
process = "hedged-maker"
id      = "btc"
args    = {{ market = "{a}", hedge = "{b}", side = "buy", max_notional = "{size}", order_notional = "1200", edge_bps = "10" }}

[sim]
seed = 1
tick = 0.02

[sim.assets.BTC]
price      = "60000"
volatility = "0"

[sim.accounts.a]
balance = "100000"

[sim.accounts.a.markets.BTC]
asset       = "BTC"
basis_noise = "0"

[sim.accounts.b]
balance = "100000"

[sim.accounts.b.markets.BTC]
asset       = "BTC"
basis_noise = "0"
"""


def config(tmp_path: Path, *, size: str = '3000', sim: str = '') -> Path:
  """An engine.sim.toml with one hedged-maker task buying on `a`, hedged on `b`, both BTC at 60000."""
  file = tmp_path / 'engine.sim.toml'
  file.write_text(TOML.format(db=tmp_path / 'engine.db', a=A, b=B, size=size) + sim)
  return file


async def test_quote_rests_at_the_edge_and_is_published(tmp_path: Path):
  """The quote rests 17 bps under `b`'s best bid (`edge_bps` 10, the maker fee on `a` 2 and the taker fee on `b` 5), and `orders` shows that same order."""
  async with simulate(config(tmp_path)) as run:
    await run.until(lambda: len(run.state('hedged-maker', 'btc', 'orders')) == 1)
    [order] = run.state('hedged-maker', 'btc', 'orders')
    [resting] = run.sim.resting(A)
    assert (order.id, order.price, order.qty) == (
      resting.id,
      resting.price,
      resting.qty,
    )
    bid = run.sim.mid(B) * Decimal('0.9999')
    assert bid * Decimal('0.9982') < order.price <= bid * Decimal('0.9983')
    assert order.qty == Decimal('0.02')


async def test_no_fill_when_the_edge_does_not_clear_fees(tmp_path: Path):
  """`a` dropping 15 bps would fill a quote 10 bps under `b`'s bid, but not the one 17 bps under it."""
  async with simulate(config(tmp_path)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    run.sim.set_basis(A, Decimal('-0.0015'))
    await asyncio.sleep(1)
    assert run.sim.position_at(A).size == 0
    assert len(run.sim.resting(A)) == 1


async def test_fill_is_hedged_once_and_streamed(tmp_path: Path):
  """When `a` drops through the quote, the fill is hedged on `b` with one confirmed `MARKET` order and both legs' fills are streamed."""
  async with simulate(config(tmp_path)) as run:
    updates: list[StreamUpdate] = []
    run.runtime.events.stream_handlers.append(updates.append)
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    run.sim.set_basis(A, Decimal('-0.003'))
    await run.until(lambda: run.sim.position_at(A).size > 0)
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    await asyncio.sleep(0.5)
    fills = [u.event for u in updates if isinstance(u.event, Fill)]
    assert {(f.market, f.maker) for f in fills} == {(A, True), (B, False)}
    hedges = [e for e in run.sim.events if isinstance(e, Placed) and e.account == 'b']
    assert [(o.type, o.qty) for o in hedges] == [
      ('MARKET', run.sim.position_at(A).size)
    ]


async def test_lagging_hedge_position_is_not_hedged_twice(tmp_path: Path):
  """With `b` answering the hedge 1 s late and its position reads 1.5 s behind, a fill is hedged with one order: no read is acted on until it shows the hedge."""
  faults = """
[[sim.faults]]
kind    = "latency"
account = "b"
method  = "place_order"
phase   = "response"
seconds = 1

[[sim.faults]]
kind    = "read_lag"
account = "b"
method  = "position"
seconds = 1.5
"""
  async with simulate(config(tmp_path, size='1200', sim=faults)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    run.sim.set_basis(A, Decimal('-0.003'))
    await run.until(lambda: run.status('hedged-maker', 'btc') == 'stopped')
    hedges = [e for e in run.sim.events if isinstance(e, Placed) and e.account == 'b']
    assert [o.qty for o in hedges] == [run.sim.position_at(A).size]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_fill_a_lagging_position_read_misses_is_hedged(tmp_path: Path):
  """With `a`'s position reads 1.5 s behind, the read a fill wakes does not show it yet; the hedger reads again and hedges it once."""
  lag = """
[[sim.faults]]
kind    = "read_lag"
account = "a"
method  = "position"
seconds = 1.5
"""
  async with simulate(config(tmp_path, size='1200', sim=lag)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    run.sim.set_basis(A, Decimal('-0.003'))
    await run.until(lambda: run.status('hedged-maker', 'btc') == 'stopped')
    hedges = [e for e in run.sim.events if isinstance(e, Placed) and e.account == 'b']
    assert [o.qty for o in hedges] == [run.sim.position_at(A).size]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_hedge_in_flight_past_confirm_pauses_with_no_quote(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """A hedge whose placement fails and lands 3.5 s later is in flight all along: the task pauses saying what to do, with no quote resting, no other hedge placed and no margin read, so `b` failing its margin reads for 1.5 s restarts nothing, and stops once `b`'s position shows it."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  fault = """
[[sim.faults]]
kind          = "ambiguous"
account       = "b"
method        = "place_order"
applied       = "yes"
applied_after = 3.5
count         = 1
"""
  async with simulate(config(tmp_path, size='1200', sim=fault)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    run.sim.set_basis(A, Decimal('-0.003'))
    await run.until(lambda: run.state('hedged-maker', 'btc', 'paused') is not None)
    run.sim.faults.add(
      Fault(kind='outage', account='b', method='collateral', duration=1.5)
    )
    await asyncio.sleep(1.5)
    reason = run.state('hedged-maker', 'btc', 'paused')
    assert f'on {B} in flight for more than 1.3 s' in reason
    assert 'check both positions, then restart the task' in reason
    assert run.sim.resting(A) == []
    assert not [e for e in run.sim.events if isinstance(e, Placed) and e.account == 'b']
    await run.until(lambda: run.status('hedged-maker', 'btc') == 'stopped')
    assert run.attempt('hedged-maker', 'btc').number == 1
    hedges = [e for e in run.sim.events if isinstance(e, Placed) and e.account == 'b']
    assert [o.qty for o in hedges] == [run.sim.position_at(A).size]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_quote_is_cancelled_before_a_hedge_with_the_hedge_books_stalled(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """With `b`'s books stalled, a sale on `b` that is not the task's is bought back with a hedge whose placement fails and never lands: the quote is cancelled before that hedge is placed, so nothing rests on `a` while the task is paused."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  async with simulate(config(tmp_path)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    run.sim.faults.add(Fault(kind='stall', account='b', stream='depth', seconds=60))
    await run.sim.market_of('b', 'BTC').place_order(
      {'qty': Decimal('-0.01'), 'price': Decimal(59000), 'type': 'MARKET'}
    )
    run.sim.faults.add(
      Fault(kind='ambiguous', account='b', method='place_order', applied='no')
    )
    await run.until(lambda: run.state('hedged-maker', 'btc', 'paused') is not None)
    assert run.sim.resting(A) == []
    assert run.state('hedged-maker', 'btc', 'orders') == ()
    assert run.attempt('hedged-maker', 'btc').number == 1


async def test_hedge_leg_moving_alone_stops_quoting(
  tmp_path: Path, caplog: pytest.LogCaptureFixture
):
  """A sale on `b` that is not the task's leaves the legs unmatched: with every hedge rejected, the quote is cancelled and none is placed, and the stop logs an error."""
  async with simulate(config(tmp_path)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    await run.sim.market_of('b', 'BTC').place_order(
      {'qty': Decimal('-0.01'), 'price': Decimal(59000), 'type': 'MARKET'}
    )
    run.sim.faults.add(Fault(kind='reject', account='b', method='place_order'))
    await run.until(lambda: 'filled 0' in caplog.text)
    await run.until(lambda: run.sim.resting(A) == [])
    await asyncio.sleep(0.5)
    assert run.sim.resting(A) == []
  errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
  assert [f'stopped with 0 on {A} against -0.01 on {B}' in e for e in errors] == [True]


async def test_stops_at_size(tmp_path: Path):
  """Each dip of `a` through the quote fills it; after the third the position is at `max_notional`, hedged, and the task stops with no quote resting."""
  async with simulate(config(tmp_path)) as run:
    for _ in range(3):
      await run.until(lambda: len(run.sim.resting(A)) == 1)
      held = run.sim.position_at(A).size
      run.sim.set_basis(A, Decimal('-0.003'))
      await run.until(lambda: run.sim.position_at(A).size > held)
      run.sim.set_basis(A, Decimal('0'))
    await asyncio.sleep(0.5)
    assert Decimal('0.049') <= run.sim.position_at(A).size <= Decimal('0.05')
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size
    await run.until(lambda: run.status('hedged-maker', 'btc') == 'stopped')
    assert run.sim.resting(A) == []


async def test_stop_cancels_the_quote(tmp_path: Path):
  """Stopping the task cancels its quote."""
  async with simulate(config(tmp_path)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    await run.stop_all()
    assert run.sim.resting(A) == []


async def test_start_cancels_orders_left_on_the_market(tmp_path: Path):
  """A kill leaves the quote resting; the restarted task cancels it before quoting again."""
  async with simulate(config(tmp_path)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    [old] = run.sim.resting(A)
    await run.kill('hedged-maker', 'btc')
    await run.until(lambda: [o.id for o in run.sim.resting(A)] not in ([], [old.id]))
    cancelled = [e.order_id for e in run.sim.events if isinstance(e, Cancelled)]
    assert old.id in cancelled
    assert len(run.sim.resting(A)) == 1


async def test_late_fill_is_not_quoted_over(tmp_path: Path):
  """With `a`'s fills 2 s late on the trades stream, a move of `b` after a fill replaces no quote until the fill arrives, so the position never passes one `order_notional`."""
  lag = """
[[sim.faults]]
kind    = "trades_lag"
account = "a"
seconds = 2
"""
  async with simulate(config(tmp_path, sim=lag)) as run:
    await run.until(lambda: len(run.sim.resting(A)) == 1)
    run.sim.set_basis(A, Decimal('-0.003'))
    await run.until(lambda: run.sim.position_at(A).size > 0)
    run.sim.set_basis(A, Decimal('0'))
    run.sim.set_basis(B, Decimal('0.001'))
    await asyncio.sleep(1)
    assert run.sim.resting(A) == []
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    assert run.sim.position_at(A).size == Decimal('0.02')
