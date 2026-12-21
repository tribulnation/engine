"""`hedged-maker` on the engine's simulated venue: it rests a quote at the edge net of fees, publishes it, hedges each fill once, stops the task at `max_notional` and cancels its market's orders at start and stop."""

from decimal import Decimal
from pathlib import Path
import asyncio

import pytest

from tribulnation.engine.runtime import StreamUpdate
from tribulnation.engine.sim.events import Cancelled, Placed
from tribulnation.engine.sim.harness import simulate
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
