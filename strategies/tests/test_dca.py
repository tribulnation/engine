"""`dca` on the engine's simulated venue: it buys on schedule, respects `max_price`, and a restart doesn't buy twice."""

from decimal import Decimal
from pathlib import Path
import asyncio

import pytest

from tribulnation.engine.sim.harness import simulate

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
args    = {{ market = "{market}", amount = "600", every = {every}{extra} }}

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
"""


def config(tmp_path: Path, *, every: float, extra: str = '', sim: str = '') -> Path:
  """An engine.sim.toml with one dca task buying 600 USD of a still BTC market (0.01 BTC at 60000), plus `sim` TOML."""
  file = tmp_path / 'engine.sim.toml'
  file.write_text(
    TOML.format(db=tmp_path / 'engine.db', market=M, every=every, extra=extra) + sim
  )
  return file


async def test_buys_every_interval(tmp_path: Path):
  """Each buy is `amount` worth: 0.01 BTC, three of them in a bit over two intervals."""
  async with simulate(config(tmp_path, every=0.3)) as run:
    await run.until(lambda: run.sim.position_at(M).size >= Decimal('0.03'))
    assert run.sim.position_at(M).size < Decimal('0.05')
    assert run.state('dca', 'btc', 'bought') >= Decimal('0.01')
    assert run.sim.resting(M) == []


async def test_skips_above_max_price(tmp_path: Path):
  """With `max_price` under the market, nothing is bought and the task keeps running."""
  async with simulate(
    config(tmp_path, every=0.1, extra=', max_price = "50000"')
  ) as run:
    await asyncio.sleep(0.5)
    assert run.sim.position_at(M).size == 0
    assert run.status('dca', 'btc') == 'running'


async def test_failed_buy_is_skipped_not_retried(tmp_path: Path):
  """A buy that raises but went through (a lost response) is not retried: the task keeps running and owns one buy, not two."""
  fault = """
[[sim.faults]]
kind    = "ambiguous"
method  = "place_order"
applied = "yes"
count   = 1
"""
  async with simulate(config(tmp_path, every=600, sim=fault)) as run:
    await run.until(lambda: run.sim.position_at(M).size > 0)
    one = run.sim.position_at(M).size
    await asyncio.sleep(0.5)
    assert one < Decimal('0.015')
    assert run.sim.position_at(M).size == one
    assert run.status('dca', 'btc') == 'running'
    assert run.state('dca', 'btc', 'bought') == 0


async def test_restart_does_not_buy_twice(tmp_path: Path):
  """A crash and restart within `every` of the last buy waits out the interval instead of buying again."""
  async with simulate(config(tmp_path, every=600)) as run:
    await run.until(lambda: run.sim.position_at(M).size > 0)
    first = run.sim.position_at(M).size
    await run.kill('dca', 'btc')
    await run.until(lambda: run.status('dca', 'btc') == 'running')
    await asyncio.sleep(0.5)
    assert run.sim.position_at(M).size == first
