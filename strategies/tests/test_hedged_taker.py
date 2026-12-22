"""`hedged-taker` on the engine's simulated venue: it takes at an edge net of fees up to `max_notional` and stops there, takes a remainder under the minimum with the last order, hedges each take with one confirmed order, before its fill is streamed, hedges only the rest of a partial fill, hedges a leg left unhedged at start, trades back what else moves the hedge leg, keeps an order in flight until its position shows it or the venue reports it unfilled, paused `RETRY` past `CONFIRM` whatever it waits for and never sent twice, reads no book while a hedge is in flight, starts again from the venue position when a fill was never counted, exits, respects margin, resumes from the venue position after a restart and logs what a stop leaves unhedged."""

from typing_extensions import Any
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
import asyncio
import logging

import pytest

from tribulnation.engine.runtime import StreamUpdate
from tribulnation.engine.sim.events import Placed
from tribulnation.engine.sim.faults import Fault
from tribulnation.engine.sim import matching
from tribulnation.engine.sim.harness import Overrides, Run, simulate
from tribulnation.strategies import hedge

pytestmark = pytest.mark.asyncio
A, B = 'a:perp:BTC', 'b:perp:BTC'

TOML = """
[engine]
processes = ["tribulnation.strategies.hedged_taker:HedgedTaker"]

[daemon]
db = "{db}"

[[tasks]]
process = "hedged-taker"
id      = "btc"
args    = {{ market = "{a}", hedge = "{b}", side = "{side}", max_notional = "{size}", order_notional = "1200"{args} }}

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
basis       = "{basis_a}"
position    = "{position}"
{market_a}
[sim.accounts.b]
balance      = "{balance_b}"
reports_fill = {reports_fill}

[sim.accounts.b.markets.BTC]
asset       = "BTC"
basis_noise = "0"
basis       = "{basis_b}"
position    = "-{position}"
"""


def config(
  tmp_path: Path,
  *,
  side: str = 'buy',
  size: str = '3000',
  basis_a: str = '0',
  basis_b: str = '0.003',
  position: str = '0',
  balance_b: str = '100000',
  reports_fill: str = 'true',
  args: str = '',
  market_a: str = '',
  sim: str = '',
) -> Path:
  """An engine.sim.toml with one hedged-taker task on two BTC markets at 60000, `b` 30 bps above `a` by default, with the sim's fees (maker 2 bps, taker 5 bps)."""
  file = tmp_path / 'engine.sim.toml'
  file.write_text(
    TOML.format(
      db=tmp_path / 'engine.db',
      a=A,
      b=B,
      side=side,
      size=size,
      basis_a=basis_a,
      basis_b=basis_b,
      position=position,
      balance_b=balance_b,
      reports_fill=reports_fill,
      args=args,
      market_a=market_a,
    )
    + sim
  )
  return file


def placed(run: Run, account: str) -> list[Placed]:
  """Orders the venue accepted on `account`."""
  return [e for e in run.sim.events if isinstance(e, Placed) and e.account == account]


def paused(run: Run) -> str | None:
  """Why the task opens no new risk, if it says so."""
  return run.state('hedged-taker', 'btc', 'paused')


def account(name: str, /, *, market: dict[str, str] = {}, **settings: Any) -> Overrides:
  """Changes account `name` of the loaded config, and its BTC market with `market`."""

  def override(data: dict[str, Any]) -> dict[str, Any]:
    table = data['sim']['accounts'][name]
    table.update(settings)
    table['markets']['BTC'].update(market)
    return data

  return override


async def test_takes_up_to_size_and_hedges_each_take_once(tmp_path: Path):
  """With `b` 30 bps above `a`, it buys `a` in orders of `order_notional` up to `max_notional` 3000, each no worse than `edge_bps` plus both taker fees (20 bps) under `b`'s bid, hedges each take with exactly one order of the same size on `b` priced 50 bps (`slippage_bps`) under its bid, publishes both legs' fills, and stops."""
  async with simulate(config(tmp_path)) as run:
    updates: list[StreamUpdate] = []
    run.runtime.events.stream_handlers.append(updates.append)
    await run.until(lambda: run.sim.position_at(A).size >= Decimal('0.049'))
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    await asyncio.sleep(0.5)
    assert run.sim.position_at(A).size <= Decimal('0.05')
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size
    takes, hedges = placed(run, 'a'), placed(run, 'b')
    assert [o.qty for o in hedges] == [o.qty for o in takes]
    assert {o.type for o in takes + hedges} == {'MARKET'}
    bid = run.sim.mid(B) * Decimal('0.9999')
    assert all(
      bid * Decimal('0.9979') < o.price <= bid * Decimal('0.998') for o in takes
    )
    assert all(
      bid * Decimal('0.994') < o.price < bid * Decimal('0.996') for o in hedges
    )
    markets = {u.event.market for u in updates if u.name == 'fills'}  # type: ignore[attr-defined]
    assert markets == {A, B}
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')


async def test_take_is_hedged_before_its_fill_is_streamed(tmp_path: Path):
  """With `a`'s fills 3 s late on the trades stream, a take is hedged within a second: its confirmed order wakes the hedger."""
  lag = """
[[sim.faults]]
kind    = "trades_lag"
account = "a"
seconds = 3
"""
  async with simulate(config(tmp_path, size='1200', sim=lag)) as run:
    await run.until(lambda: run.sim.position_at(A).size > 0)
    await run.until(
      lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size, timeout=1
    )


async def test_last_order_takes_a_remainder_under_the_minimum(tmp_path: Path):
  """With a 500 minimum order on `a`, `max_notional` 1650 leaves 450 after one `order_notional` of 1200, so the one order takes all 1650 and the task stops."""
  cfg = config(tmp_path, size='1650', market_a='min_value = "500"')
  async with simulate(cfg) as run:
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert [o.qty for o in placed(run, 'a')] == [Decimal('0.027')]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_no_trade_when_the_edge_does_not_clear_fees(tmp_path: Path):
  """With `b` 20 bps above `a`, the gross edge clears `edge_bps` 10 but not with both taker fees (10 bps): nothing is taken."""
  async with simulate(config(tmp_path, basis_b='0.002')) as run:
    await asyncio.sleep(1)
    assert run.sim.position_at(A).size == 0
    assert run.status('hedged-taker', 'btc') == 'running'


async def test_resumes_from_the_venue_position(tmp_path: Path):
  """Holding a hedged 0.03 long on `a` already, a buy of `max_notional` 3000 (0.05) adds only the 0.02 left."""
  async with simulate(config(tmp_path, position='0.03')) as run:
    await run.until(lambda: run.sim.position_at(A).size >= Decimal('0.049'))
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    await asyncio.sleep(0.5)
    assert run.sim.position_at(A).size <= Decimal('0.05')


async def test_no_edge_no_trade(tmp_path: Path):
  """With both markets at the same price, nothing is taken."""
  async with simulate(config(tmp_path, basis_b='0')) as run:
    await asyncio.sleep(0.5)
    assert run.sim.position_at(A).size == 0
    assert run.status('hedged-taker', 'btc') == 'running'


async def test_exits_by_trading_the_other_way(tmp_path: Path):
  """`side = sell` with `max_notional = 0` sells a hedged 0.05 long on `a` back to flat while `a` is above `b`."""
  cfg = config(
    tmp_path, side='sell', size='0', basis_a='0.003', basis_b='0', position='0.05'
  )
  async with simulate(cfg) as run:
    await run.until(lambda: run.sim.position_at(A).size <= Decimal('0.001'))
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    await asyncio.sleep(0.5)
    assert run.sim.position_at(A).size >= 0
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_partial_hedge_rehedges_only_the_rest(tmp_path: Path):
  """A hedge that fills half is followed by one hedge of the other half, not of the whole."""
  fault = """
[[sim.faults]]
kind     = "partial"
account  = "b"
method   = "place_order"
fraction = "0.5"
count    = 1
"""
  async with simulate(config(tmp_path, size='1200', sim=fault)) as run:
    await run.until(lambda: run.sim.position_at(A).size > 0)
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    await asyncio.sleep(0.5)
    [take] = placed(run, 'a')
    first, rest = placed(run, 'b')
    assert first.qty == take.qty > rest.qty
    assert run.sim.position_at(B).size == -take.qty


async def test_leg_left_unhedged_at_start_is_hedged(tmp_path: Path):
  """Starting with 0.02 long on `a` and nothing on `b`, it sells 0.02 on `b` with one order before anything else."""
  cfg = config(tmp_path, basis_b='0', position='0.02')
  async with simulate(cfg, account('b', market={'position': '0'})) as run:
    await run.until(lambda: run.sim.position_at(B).size == Decimal('-0.02'))
    await asyncio.sleep(1.5)
    assert [(o.side, o.qty) for o in placed(run, 'b')] == [(-1, Decimal('0.02'))]
    assert placed(run, 'a') == []


async def test_hedge_leg_moved_by_more_than_the_hedge_is_traded_back(tmp_path: Path):
  """With `b` answering the hedge 1 s late and 0.005 more sold on `b` meanwhile, the hedger sees its fill in the position, reads again and buys the 0.005 back."""
  latency = """
[[sim.faults]]
kind    = "latency"
account = "b"
method  = "place_order"
phase   = "response"
seconds = 1
"""
  async with simulate(config(tmp_path, size='1200', sim=latency)) as run:
    await run.until(lambda: run.sim.position_at(B).size < 0)
    run.sim.set_position(B, run.sim.position_at(B).size - Decimal('0.005'))
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    [take] = placed(run, 'a')
    assert [(o.side, o.qty) for o in placed(run, 'b')] == [
      (-1, take.qty),
      (1, Decimal('0.005')),
    ]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_failed_hedge_placement_that_lands_late_is_hedged_once(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """A hedge whose placement fails and lands 3.5 s later, long after `CONFIRM`, is in flight all along: the task pauses saying what to do, places no other hedge and reads no book, so `b` failing its book reads for 1.5 s restarts nothing, and carries on by itself once `b`'s position shows it."""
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
    await run.until(lambda: paused(run) is not None)
    assert f'on {B} in flight for more than 1.3 s' in paused(run)
    run.sim.faults.add(Fault(kind='outage', account='b', method='depth', duration=1.5))
    await asyncio.sleep(1.5)
    assert placed(run, 'b') == []
    await run.until(lambda: paused(run) is None)
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert run.attempt('hedged-taker', 'btc').number == 1
    assert [o.qty for o in placed(run, 'b')] == [o.qty for o in placed(run, 'a')]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_failed_hedge_placement_that_never_lands_pauses_until_restarted(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
  """A hedge whose placement fails and never lands stays in flight: past `CONFIRM` the task logs one error and pauses saying what to do, sends no second hedge and does not stop at the cap; a restart reads the positions afresh and hedges."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  fault = """
[[sim.faults]]
kind    = "ambiguous"
account = "b"
method  = "place_order"
applied = "no"
count   = 1
"""
  async with simulate(config(tmp_path, size='1200', sim=fault)) as run:
    await run.until(lambda: paused(run) is not None)
    await asyncio.sleep(1.5)
    assert 'check both positions, then restart the task' in paused(run)
    assert len([r for r in caplog.records if r.levelno >= logging.ERROR]) == 1
    assert placed(run, 'b') == []
    assert run.status('hedged-taker', 'btc') == 'running'
    assert run.attempt('hedged-taker', 'btc').number == 1
    await run.kill('hedged-taker', 'btc')
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert [o.qty for o in placed(run, 'b')] == [o.qty for o in placed(run, 'a')]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_hedge_leg_moved_the_other_way_in_flight_pauses(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """With `b` answering the hedge 1 s late and 0.005 bought on `b` meanwhile, `b`'s position never shows the whole fill: the task pauses naming the order and sends no other hedge; a restart sells the 0.005."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  latency = """
[[sim.faults]]
kind    = "latency"
account = "b"
method  = "place_order"
phase   = "response"
seconds = 1
"""
  async with simulate(config(tmp_path, size='1200', sim=latency)) as run:
    await run.until(lambda: run.sim.position_at(B).size < 0)
    run.sim.set_position(B, run.sim.position_at(B).size + Decimal('0.005'))
    await run.until(lambda: paused(run) is not None)
    [first] = placed(run, 'b')
    assert f'order of -{first.qty} on {B} in flight' in paused(run)
    await asyncio.sleep(1.5)
    assert placed(run, 'b') == [first]
    assert run.status('hedged-taker', 'btc') == 'running'
    await run.kill('hedged-taker', 'btc')
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert [(o.side, o.qty) for o in placed(run, 'b')] == [
      (-1, first.qty),
      (-1, Decimal('0.005')),
    ]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_hedge_placement_that_does_not_answer_pauses(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """With `b` holding the hedge placement back for 2 s, the task pauses `RETRY` past `CONFIRM` after placing it, before `b` has answered or applied it; once the hedge fills, it carries on by itself."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  latency = """
[[sim.faults]]
kind    = "latency"
account = "b"
method  = "place_order"
seconds = 2
count   = 1
"""
  async with simulate(config(tmp_path, size='1200', sim=latency)) as run:
    await run.until(lambda: paused(run) is not None)
    assert f'on {B} in flight for more than 1.3 s' in paused(run)
    assert placed(run, 'b') == []
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert run.attempt('hedged-taker', 'btc').number == 1
    assert [o.qty for o in placed(run, 'b')] == [o.qty for o in placed(run, 'a')]


async def test_hedge_that_starts_while_the_taker_reads_stops_the_take(tmp_path: Path):
  """With `a` answering its book reads 2 s late, a hedge that starts while the taker waits for one, and stays in flight, stops that take: nothing is taken though the edge is there."""
  latency = """
[[sim.faults]]
kind    = "latency"
account = "a"
method  = "depth"
seconds = 2
"""
  async with simulate(config(tmp_path, sim=latency)) as run:
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'running')
    await asyncio.sleep(1.5)
    await run.sim.market_of('b', 'BTC').place_order(
      {'qty': Decimal('-0.01'), 'price': Decimal(59000), 'type': 'MARKET'}
    )
    run.sim.faults.add(
      Fault(kind='ambiguous', account='b', method='place_order', applied='no')
    )
    await asyncio.sleep(2)
    assert placed(run, 'a') == []
    assert [(o.side, o.qty) for o in placed(run, 'b')] == [(-1, Decimal('0.01'))]


async def test_finished_orders_the_venues_no_longer_find_are_read_from_the_positions(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
  """With both venues reporting no fill and answering `None` for a finished order, each take and each hedge is over once its position shows it: every take is hedged once, with no pause and no restart."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  monkeypatch.setattr(matching, 'FINISHED_KEPT', 0)
  cfg = config(tmp_path, size='2400', reports_fill='false')
  async with simulate(cfg, account('a', reports_fill=False)) as run:
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert run.attempt('hedged-taker', 'btc').number == 1
    assert len(placed(run, 'a')) == 2
    assert [o.qty for o in placed(run, 'b')] == [o.qty for o in placed(run, 'a')]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size
  assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_failing_order_lookup_keeps_the_hedge_in_flight(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """With `b` reporting no fill, failing every order lookup and its position reads 1.5 s behind, the hedge stays in flight with the task paused and not restarted; once `b`'s position shows it, the task carries on with one hedge placed."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  faults = """
[[sim.faults]]
kind    = "outage"
account = "b"
method  = "query_order"

[[sim.faults]]
kind    = "read_lag"
account = "b"
method  = "position"
seconds = 1.5
"""
  cfg = config(tmp_path, size='1200', reports_fill='false', sim=faults)
  async with simulate(cfg) as run:
    await run.until(lambda: paused(run) is not None)
    [first] = placed(run, 'b')
    assert f'order of -{first.qty} on {B} in flight' in paused(run)
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert run.attempt('hedged-taker', 'btc').number == 1
    assert placed(run, 'b') == [first]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_unknown_hedge_the_venue_reports_unfilled_is_sent_again(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """A hedge that fills nothing, on a venue that reports no fill and answers the lookup late, is unknown until `b` reports it final with no fill; it is then sent again and fills."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  faults = """
[[sim.faults]]
kind     = "partial"
account  = "b"
method   = "place_order"
fraction = "0"
count    = 1

[[sim.faults]]
kind    = "latency"
account = "b"
method  = "query_order"
seconds = 1.5
count   = 2
"""
  cfg = config(tmp_path, size='1200', reports_fill='false', sim=faults)
  async with simulate(cfg) as run:
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert run.attempt('hedged-taker', 'btc').number == 1
    [take] = placed(run, 'a')
    assert [o.qty for o in placed(run, 'b')] == [take.qty, take.qty]
    assert run.sim.position_at(B).size == -take.qty


async def test_unknown_hedge_the_venue_reports_filled_is_not_sent_again(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """A hedge whose fill `b` does not report, with the order lookups failing until `CONFIRM` is over and `b`'s position reads 1.5 s behind, is then reported final and filled: it stays in flight until the position shows it, and one hedge is placed."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  faults = """
[[sim.faults]]
kind    = "outage"
account = "b"
method  = "query_order"
count   = 2

[[sim.faults]]
kind    = "read_lag"
account = "b"
method  = "position"
seconds = 1.5
"""
  cfg = config(tmp_path, size='1200', reports_fill='false', sim=faults)
  async with simulate(cfg) as run:
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert run.attempt('hedged-taker', 'btc').number == 1
    assert [o.qty for o in placed(run, 'b')] == [o.qty for o in placed(run, 'a')]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_failed_take_that_lands_late_is_counted_and_hedged_once(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
  """A take whose placement fails and lands 1.5 s later is in flight all along: the task pauses saying what to do and takes no more; once `a`'s position shows it, it is counted toward `max_notional` and hedged once."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  fault = """
[[sim.faults]]
kind          = "ambiguous"
account       = "a"
method        = "place_order"
applied       = "yes"
applied_after = 1.5
count         = 1
"""
  async with simulate(config(tmp_path, size='1200', sim=fault)) as run:
    await run.until(lambda: paused(run) is not None)
    assert f'on {A} in flight' in paused(run)
    assert placed(run, 'a') == []
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert run.attempt('hedged-taker', 'btc').number == 1
    assert len(placed(run, 'a')) == 1
    assert [o.qty for o in placed(run, 'b')] == [o.qty for o in placed(run, 'a')]
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_take_answered_late_does_not_fail_the_task(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
  """With `a` answering the take 3 s late, its fill is hedged from the positions at once; the take is in flight and the task paused until the answer, with no restart for a fill not counted yet."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  latency = """
[[sim.faults]]
kind    = "latency"
account = "a"
method  = "place_order"
phase   = "response"
seconds = 3
count   = 1
"""
  async with simulate(config(tmp_path, size='1200', sim=latency)) as run:
    await run.until(lambda: paused(run) is not None)
    assert f'on {A} in flight' in paused(run)
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size < 0
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'stopped')
    assert run.attempt('hedged-taker', 'btc').number == 1
    assert 'its fills add up' not in caplog.text
    assert len(placed(run, 'a')) == len(placed(run, 'b')) == 1


async def test_hedge_that_fills_keeps_the_pause_of_a_take_in_flight(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
  """While the task is paused for a take that never lands, a sale on `b` that is not the task's is bought back; that hedge leaves the take's pause in place, and its error is logged once."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  fault = """
[[sim.faults]]
kind    = "ambiguous"
account = "a"
method  = "place_order"
applied = "no"
count   = 1
"""
  async with simulate(config(tmp_path, sim=fault)) as run:
    await run.until(lambda: paused(run) is not None)
    await run.sim.market_of('b', 'BTC').place_order(
      {'qty': Decimal('-0.01'), 'price': Decimal(59000), 'type': 'MARKET'}
    )
    await run.until(lambda: len(placed(run, 'b')) == 2)
    await asyncio.sleep(1.5)
    assert run.sim.position_at(B).size == 0
    assert f'on {A} in flight' in paused(run)
    assert len([r for r in caplog.records if r.levelno >= logging.ERROR]) == 1


async def test_fill_no_take_returned_fails_the_task(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
  """A buy on `a` that no take of the task returned is hedged from the positions; its fills no longer add up to `a`'s position, so the task fails, to start again from the venue's."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  async with simulate(config(tmp_path, basis_b='0', position='0.03')) as run:
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'running')
    await run.sim.market_of('a', 'BTC').place_order(
      {'qty': Decimal('0.01'), 'price': Decimal(61000), 'type': 'MARKET'}
    )
    await run.until(lambda: run.sim.position_at(B).size == Decimal('-0.04'))
    await run.until(lambda: 'its fills add up to 0.03' in caplog.text)
    await run.until(lambda: run.status('hedged-taker', 'btc') != 'running')


async def test_margin_caps_size(tmp_path: Path):
  """With 100 USD on the hedge venue (1000 of capacity at 10x), it opens no more than the venue can hold."""
  async with simulate(config(tmp_path, size='10000', balance_b='100')) as run:
    await run.until(lambda: run.sim.position_at(A).size > 0)
    await asyncio.sleep(1)
    notional = -run.sim.position_at(B).size * 60000
    assert 0 < notional <= 1000
    assert run.sim.position_at(A).size == -run.sim.position_at(B).size


async def test_tight_margin_pauses(tmp_path: Path):
  """With a held position above `max_margin_ratio`, it says why in `paused` and opens nothing."""
  cfg = config(
    tmp_path, size='10000', position='0.03', args=', max_margin_ratio = "0.0001"'
  )
  async with simulate(cfg) as run:
    await run.until(lambda: run.state('hedged-taker', 'btc', 'paused') is not None)
    await asyncio.sleep(0.3)
    assert 'margin ratio' in run.state('hedged-taker', 'btc', 'paused')
    assert run.sim.position_at(A).size == Decimal('0.03')


async def test_restart_does_not_trade_size_twice(
  tmp_path: Path, caplog: pytest.LogCaptureFixture
):
  """A kill and restart mid-entry carries on from the venue position: it stops at `max_notional`, with both legs matching and no error."""
  async with simulate(config(tmp_path)) as run:
    await run.until(
      lambda: 0 < run.sim.position_at(A).size == -run.sim.position_at(B).size
    )
    await run.kill('hedged-taker', 'btc')
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'running')
    await run.until(lambda: run.sim.position_at(A).size >= Decimal('0.049'))
    await asyncio.sleep(0.5)
    assert run.sim.position_at(A).size <= Decimal('0.05')
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size
  assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_rejected_hedge_blocks_new_takes(
  tmp_path: Path, caplog: pytest.LogCaptureFixture
):
  """With every hedge rejected, the first take's hedge is retried once a second, across a kill, and nothing more is taken."""
  fault = """
[[sim.faults]]
kind    = "reject"
account = "b"
method  = "place_order"
"""
  async with simulate(config(tmp_path, sim=fault)) as run:
    await run.until(lambda: run.sim.position_at(A).size > 0)
    taken = run.sim.position_at(A).size
    await run.until(lambda: 'filled 0' in caplog.text)
    await run.kill('hedged-taker', 'btc')
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'running')
    caplog.clear()
    await run.until(lambda: 'filled 0' in caplog.text)
    await asyncio.sleep(1.5)
    assert caplog.text.count('filled 0') <= 3
    assert run.sim.position_at(A).size == taken
    assert run.sim.position_at(B).size == 0


async def test_stop_with_a_leg_unhedged_logs_an_error(
  tmp_path: Path, caplog: pytest.LogCaptureFixture
):
  """Stopped while every hedge is rejected, it logs both positions as an error."""
  fault = """
[[sim.faults]]
kind    = "reject"
account = "b"
method  = "place_order"
"""
  async with simulate(config(tmp_path, sim=fault)) as run:
    await run.until(lambda: 'filled 0' in caplog.text)
    taken = run.sim.position_at(A).size
  [error] = [r for r in caplog.records if r.levelno >= logging.ERROR]
  assert f'stopped with {taken} on {A}' in error.getMessage()
  assert 'hedge the rest by hand' in error.getMessage()


async def test_stop_after_the_hedge_leg_moved_logs_an_error(
  tmp_path: Path, caplog: pytest.LogCaptureFixture
):
  """Read as hedged at 0.03, then `b`'s position gone without a fill (a liquidation): the stop logs the 0.03 left on `a` as an error."""
  async with simulate(config(tmp_path, basis_b='0', position='0.03')) as run:
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'running')
    await asyncio.sleep(0.5)
    run.sim.set_position(B, Decimal(0))
  [error] = [r for r in caplog.records if r.levelno >= logging.ERROR]
  assert f'stopped with 0.03 on {A} against 0 on {B}' in error.getMessage()


async def test_stop_with_less_than_the_hedge_minimum_logs_no_error(
  tmp_path: Path, caplog: pytest.LogCaptureFixture
):
  """Holding 0.001 on `a` that `b`'s 100 minimum order can't hedge, it places nothing on `b` and the stop logs it as info."""
  caplog.set_level(logging.INFO)
  cfg = config(tmp_path, basis_b='0', position='0.001')
  hedge_market = {'position': '0', 'min_value': '100'}
  async with simulate(cfg, account('b', market=hedge_market)) as run:
    await asyncio.sleep(1)
    assert placed(run, 'b') == []
  assert f'-0.001 on {B} left unhedged, under its minimum' in caplog.text
  assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
