"""`hedged-taker` on the engine's simulated venue: it takes at an edge up to `size`, hedges every fill, retries a partial hedge, exits, respects margin and resumes from the venue position after a restart."""

from decimal import Decimal
from pathlib import Path
import asyncio
import logging

import pytest

from tribulnation.engine.runtime import StreamUpdate
from tribulnation.engine.sim.harness import simulate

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
args    = {{ market = "{a}", hedge = "{b}", side = "{side}", size = "{size}", slice = "1200", every = 0.1{args} }}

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

[sim.accounts.b]
balance = "{balance_b}"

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
  basis_b: str = '0.002',
  position: str = '0',
  balance_b: str = '100000',
  args: str = '',
  sim: str = '',
) -> Path:
  """An engine.sim.toml with one hedged-taker task on two BTC markets at 60000, `b` 20 bps above `a` by default."""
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
      args=args,
    )
    + sim
  )
  return file


async def test_takes_up_to_size_and_hedges(tmp_path: Path):
  """With `b` 20 bps above `a`, it buys `a` in slices up to 3000 USD, sells as much on `b`, and publishes both legs' fills."""
  async with simulate(config(tmp_path)) as run:
    updates: list[StreamUpdate] = []
    run.runtime.events.stream_handlers.append(updates.append)
    await run.until(lambda: run.sim.position_at(A).size >= Decimal('0.049'))
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    await asyncio.sleep(0.5)
    assert run.sim.position_at(A).size <= Decimal('0.05')
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size
    markets = {u.event.market for u in updates if u.name == 'fills'}  # type: ignore[attr-defined]
    assert markets == {A, B}


async def test_resumes_from_the_venue_position(tmp_path: Path):
  """Holding a hedged 0.03 long on `a` already, a buy of `size` 3000 (0.05) adds only the 0.02 left."""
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
  """`side = sell` with `size = 0` sells a hedged 0.05 long on `a` back to flat while `a` is above `b`."""
  cfg = config(
    tmp_path, side='sell', size='0', basis_a='0.002', basis_b='0', position='0.05'
  )
  async with simulate(cfg) as run:
    await run.until(lambda: run.sim.position_at(A).size <= Decimal('0.001'))
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    await asyncio.sleep(0.5)
    assert run.sim.position_at(A).size >= 0
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_partial_hedge_is_retried(tmp_path: Path):
  """A hedge that fills half is topped up until both legs match."""
  fault = """
[[sim.faults]]
kind     = "partial"
account  = "b"
method   = "place_order"
fraction = "0.5"
count    = 1
"""
  async with simulate(config(tmp_path, sim=fault)) as run:
    await run.until(lambda: run.sim.position_at(A).size >= Decimal('0.049'))
    await run.until(lambda: run.sim.position_at(B).size == -run.sim.position_at(A).size)
    await asyncio.sleep(0.5)
    assert run.sim.position_at(B).size == -run.sim.position_at(A).size


async def test_margin_fraction_caps_size(tmp_path: Path):
  """With 200 USD on the hedge venue (2000 of capacity at 10x), it uses at most half of it."""
  async with simulate(config(tmp_path, size='10000', balance_b='200')) as run:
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
  """A kill and restart mid-entry carries on from the venue position: it stops at `size`, with both legs matching and no error."""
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


async def test_failing_hedge_blocks_new_takes(
  tmp_path: Path, caplog: pytest.LogCaptureFixture
):
  """With every hedge rejected, the first take is retried on `b` with an error logged, across a kill, and nothing more is taken."""
  fault = """
[[sim.faults]]
kind    = "reject"
account = "b"
method  = "place_order"
"""
  async with simulate(config(tmp_path, sim=fault)) as run:
    await run.until(lambda: run.sim.position_at(A).size > 0)
    taken = run.sim.position_at(A).size
    await run.until(lambda: 'not filled; retrying' in caplog.text)
    await run.kill('hedged-taker', 'btc')
    await run.until(lambda: run.status('hedged-taker', 'btc') == 'running')
    caplog.clear()
    await run.until(lambda: 'not filled; retrying' in caplog.text)
    assert run.sim.position_at(A).size == taken
    assert run.sim.position_at(B).size == 0
