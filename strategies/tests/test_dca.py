"""`dca` on the engine's simulated venue: one capped market buy per clock slot, sized from the ask, until `total_notional` is spent."""

from decimal import Decimal
from pathlib import Path
import asyncio

import pytest

from tribulnation.engine.sim.events import Placed
from tribulnation.engine.sim.harness import Run, simulate

pytestmark = pytest.mark.asyncio
M = 'a:perp:BTC'

TOML = """
[engine]
processes = ["tribulnation.strategies.dca:Dca"]

[daemon]
db = "{db}"

[[tasks]]
process = "dca"
id      = "btc"
args    = {{ market = "{market}", order_notional = "{notional}", total_notional = "{total}", interval = 0.2, max_price = "61000" }}

[sim]
seed = 1
tick = 0.02

[sim.assets.BTC]
price      = "59999.9"
volatility = "0"

[sim.accounts.a]
balance = "100000"

[sim.accounts.a.markets.BTC]
asset       = "BTC"
basis_noise = "0"
half_spread = "0"
"""


def config(tmp_path: Path, *, notional: str, total: str, sim: str = '') -> Path:
  """An engine.sim.toml with one dca task on a still BTC market whose ask is 60000 (one tick over the mid), buying every 0.2 s, plus `sim` TOML."""
  file = tmp_path / 'engine.sim.toml'
  text = TOML.format(
    db=tmp_path / 'engine.db', market=M, notional=notional, total=total
  )
  file.write_text(text + sim)
  return file


def placed(run: Run) -> list[Placed]:
  """Orders the venue accepted."""
  return [e for e in run.sim.events if isinstance(e, Placed)]


async def test_buys_on_slots_until_total(tmp_path: Path):
  """600 of 2000 per slot: three market buys of 0.01 BTC capped at `max_price`, a slot apart, then it stops."""
  async with simulate(config(tmp_path, notional='600', total='2000')) as run:
    await run.until(lambda: run.status('dca', 'btc') == 'stopped')
    buys = placed(run)
    assert [(b.qty, b.price, b.type) for b in buys] == 3 * [
      (Decimal('0.01'), Decimal('61000'), 'MARKET')
    ]
    assert all(0.15 < b.time - a.time < 0.25 for a, b in zip(buys, buys[1:]))
    assert run.sim.position_at(M).size == Decimal('0.03')
    assert run.state('dca', 'btc', 'spent') == Decimal('1800')


async def test_skips_below_min_size(tmp_path: Path):
  """30 at 60000 is under the 0.001 BTC minimum: no order, and it keeps running."""
  async with simulate(config(tmp_path, notional='30', total='100')) as run:
    await asyncio.sleep(0.5)
    assert placed(run) == []
    assert run.status('dca', 'btc') == 'running'
    assert run.state('dca', 'btc', 'spent') == 0


async def test_spent_uses_reported_fill(tmp_path: Path):
  """A buy that fills half counts half: 300 spent of 600, so a second buy would overshoot and it stops."""
  fault = """
[[sim.faults]]
kind     = "partial"
method   = "place_order"
fraction = "0.5"
count    = 1
"""
  async with simulate(config(tmp_path, notional='600', total='600', sim=fault)) as run:
    await run.until(lambda: run.status('dca', 'btc') == 'stopped')
    assert len(placed(run)) == 1
    assert run.state('dca', 'btc', 'spent') == Decimal('300')
