"""`hedged-taker` on the engine's simulated venue: it takes at an edge net of fees up to `max_notional` and stops there, takes a remainder under the minimum with the last order, hedges each take with one confirmed order, hedges only the rest of a partial fill, pauses on an unknown fill, exits, respects margin and resumes from the venue position after a restart."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
import asyncio
import logging

import pytest

from tribulnation.engine.runtime import StreamUpdate
from tribulnation.engine.sim.events import Placed
from tribulnation.engine.sim.harness import Run, simulate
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


async def test_unknown_hedge_fill_pauses(
  tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
):
  """When `b` can't confirm the hedge's fill in time, it logs an error, pauses, and neither hedges again nor takes more."""
  monkeypatch.setattr(hedge, 'CONFIRM', timedelta(milliseconds=300))
  fault = """
[[sim.faults]]
kind    = "outage"
account = "b"
method  = "query_order"
"""
  async with simulate(config(tmp_path, reports_fill='false', sim=fault)) as run:
    await run.until(lambda: run.state('hedged-taker', 'btc', 'paused') is not None)
    assert 'unknown' in run.state('hedged-taker', 'btc', 'paused')
    await asyncio.sleep(1)
    assert len(placed(run, 'a')) == len(placed(run, 'b')) == 1
  assert 'check both positions' in caplog.text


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
  """With every hedge rejected, the first take's hedge is retried, across a kill, and nothing more is taken."""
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
    assert run.sim.position_at(A).size == taken
    assert run.sim.position_at(B).size == 0
