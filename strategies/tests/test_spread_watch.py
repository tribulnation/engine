"""`spread-watch` on the engine's simulated venue: its States follow the book."""

import logging
from decimal import Decimal
from pathlib import Path

import pytest

from tribulnation.engine.sim.harness import simulate

pytestmark = pytest.mark.asyncio
M = 'a:perp:BTC'

TOML = """
[engine]
processes = ["tribulnation.strategies.spread_watch:SpreadWatch"]

[daemon]
db = "{db}"

[[tasks]]
process = "spread-watch"
id      = "btc"
args    = {{ market = "{market}", log_every = 0 }}

[sim]
seed = 1
tick = 0.02

[sim.assets.BTC]
price      = "60000"
volatility = "0"

[sim.accounts.a.markets.BTC]
asset       = "BTC"
half_spread = "0.0001"
basis_noise = "0"
"""


def is_spread_warning(record: logging.LogRecord) -> bool:
  """A warning from the strategy's own spread log line, not from the engine, the sim or the SDK."""
  return record.levelname == 'WARNING' and record.getMessage().startswith('spread ')


@pytest.fixture
def path(tmp_path: Path) -> Path:
  """An engine.sim.toml with one spread-watch task on a still BTC market, 2 bps wide."""
  file = tmp_path / 'engine.sim.toml'
  file.write_text(TOML.format(db=tmp_path / 'engine.db', market=M))
  return file


async def test_states_follow_the_book(path: Path, caplog: pytest.LogCaptureFixture):
  """The spread and its basis points match the sim's book and follow it when it widens, logged as a warning."""
  async with simulate(path) as run:
    await run.until(lambda: run.state('spread-watch', 'btc', 'spread_bps') is not None)
    spread = run.state('spread-watch', 'btc', 'spread')
    bps = run.state('spread-watch', 'btc', 'spread_bps')
    assert spread > 0
    assert Decimal('1.5') < bps < Decimal('2.5')
    assert abs(bps - spread / run.sim.mid(M) * 10_000) < Decimal('0.01')
    assert not [r for r in caplog.records if is_spread_warning(r)]

    run.sim.set_book(M, {'half_spread': '0.001'})
    await run.until(lambda: run.state('spread-watch', 'btc', 'spread_bps') > 15)
    assert run.state('spread-watch', 'btc', 'spread') > 9 * spread
    await run.until(lambda: any(is_spread_warning(r) for r in caplog.records))
    assert run.status('spread-watch', 'btc') == 'running'
    assert run.sim.resting(M) == []
