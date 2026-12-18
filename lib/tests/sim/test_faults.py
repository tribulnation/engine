"""Every fault kind, through the SDK surface: latency, ambiguous outcomes, rejects, rate limits, partial fills, stream faults, lagged reads and outages."""

from typing_extensions import Any, AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from decimal import Decimal
import asyncio
import time

import pytest

from tribulnation.sdk import NetworkError, OrderRejected, RateLimited
from tribulnation.sdk.market import Order, Trade

from tribulnation.engine.sim import Fault, SimMarkets
from tribulnation.engine.sim.events import FaultApplied, Fill, Placed

from sim_helpers import config

pytestmark = pytest.mark.asyncio
M = 'a:perp:BTC'
IOC: Order = {'type': 'MARKET', 'qty': Decimal('0.1'), 'price': Decimal('60100')}
QUOTE: Order = {'type': 'POST_ONLY', 'qty': Decimal('0.1'), 'price': Decimal('59000')}


@asynccontextmanager
async def venue(**kwargs: Any) -> AsyncIterator[SimMarkets]:
  """A running sim with account `a` only, unless `accounts` says otherwise."""
  async with SimMarkets(config(**{'accounts': {'a': {}}, **kwargs})) as sim:
    yield sim


def placed(sim: SimMarkets) -> list[Placed]:
  """Orders the venue accepted."""
  return [e for e in sim.events if isinstance(e, Placed)]


async def test_request_latency_delays_the_call():
  """Request-phase latency holds the call back before it applies."""
  async with venue() as sim:
    market = await sim.market(M)
    sim.faults.add(Fault(kind='latency', method='place_order', seconds=0.3))
    call = asyncio.create_task(market.place_order(QUOTE))
    await asyncio.sleep(0.1)
    assert placed(sim) == []
    await call
    assert len(placed(sim)) == 1


async def test_response_latency_fills_before_the_answer():
  """Response-phase latency applies at once: the fill is on the trades stream before the IOC answers."""
  async with venue() as sim:
    market = await sim.market(M)
    sim.faults.add(
      Fault(kind='latency', method='place_order', seconds=0.3, phase='response')
    )
    async with market.trades_stream() as trades:
      call = asyncio.create_task(market.place_order(IOC))
      trade = await asyncio.wait_for(anext(aiter(trades)), 0.2)
      assert not call.done()
      response = await call
    assert trade.order_id == response.id
    assert await market.delta() == Decimal('0.1')


async def test_ambiguous_applied_or_not():
  """An ambiguous call raises `NetworkError` whether or not it took effect."""
  async with venue() as sim:
    market = await sim.market(M)
    sim.faults.add(
      Fault(kind='ambiguous', method='place_order', applied='yes', count=1)
    )
    with pytest.raises(NetworkError):
      await market.place_order(QUOTE)
    assert len(sim.resting(M)) == 1
    sim.faults.add(Fault(kind='ambiguous', method='place_order', applied='no', count=1))
    with pytest.raises(NetworkError):
      await market.place_order(QUOTE)
    assert len(sim.resting(M)) == 1
    assert len([e for e in sim.events if isinstance(e, FaultApplied)]) == 2


async def test_ambiguous_late_landing():
  """With `applied_after`, the call raises at once and lands later: a ghost order."""
  async with venue() as sim:
    market = await sim.market(M)
    sim.faults.add(
      Fault(kind='ambiguous', method='place_order', applied='yes', applied_after=0.2)
    )
    with pytest.raises(NetworkError):
      await market.place_order(QUOTE)
    assert sim.resting(M) == []
    await asyncio.sleep(0.3)
    assert len(sim.resting(M)) == 1


async def test_ambiguous_replace_lands_only_its_cancel():
  """`applied='cancel'` on a replace cancels the old order and places nothing."""
  async with venue() as sim:
    market = await sim.market(M)
    old = await market.place_order(QUOTE)
    sim.faults.add(Fault(kind='ambiguous', method='replace_orders', applied='cancel'))
    with pytest.raises(NetworkError):
      await market.replace_orders([(old.id, {**QUOTE, 'price': Decimal('59100')})])
    assert sim.resting(M) == []
    assert len(placed(sim)) == 1


async def test_reject_and_rate_limit_apply_nothing():
  """`reject` refuses placements (reads unaffected); `rate_limit` refuses any call in scope."""
  async with venue() as sim:
    market = await sim.market(M)
    with sim.faults.active(Fault(kind='reject')):
      with pytest.raises(OrderRejected):
        await market.place_order(QUOTE)
      assert await market.open_orders() == []
    with sim.faults.active(Fault(kind='rate_limit', method='open_orders')):
      with pytest.raises(RateLimited):
        await market.open_orders()
      await market.place_order(QUOTE)
    assert len(placed(sim)) == 1


async def test_reject_applies_per_placement_and_after_a_replace_cancel():
  """A rejected replace has cancelled its old order (the SDK contract); a batch rejects entries, not the call."""
  async with venue() as sim:
    market = await sim.market(M)
    old = await market.place_order(QUOTE)
    with sim.faults.active(Fault(kind='reject', method='replace_orders')):
      [result] = await market.replace_orders([(old.id, QUOTE)])
    assert isinstance(result, OrderRejected)
    assert sim.resting(M) == []
    with sim.faults.active(Fault(kind='reject', count=1)):
      first, second = await market.place_orders([QUOTE, QUOTE])
    assert isinstance(first, OrderRejected) and not isinstance(second, Exception)
    assert len(sim.resting(M)) == 1


async def test_partial_fills_a_fraction_of_an_ioc():
  """`partial` makes an IOC fill only its fraction."""
  async with venue() as sim:
    market = await sim.market(M)
    sim.faults.add(Fault(kind='partial', fraction=Decimal('0.3')))
    response = await market.place_order({**IOC, 'qty': Decimal('1')})
    assert response.filled_qty == Decimal('0.3')


async def test_depth_stall_then_resume():
  """A depth stall delivers nothing for its seconds, then the latest book again."""
  async with venue() as sim:
    market = await sim.market(M)
    async with market.depth_stream() as books:
      await anext(aiter(books))
      fault = sim.faults.add(Fault(kind='stall', stream='depth', seconds=0.3, count=1))
      start = time.monotonic()
      await anext(aiter(books))
      assert time.monotonic() - start >= 0.25
      assert sim.faults.applications(fault) == 1


async def test_trades_stall_holds_fills_in_order():
  """A trades stall holds fills back without losing any, then delivers them in order."""
  async with venue() as sim:
    market = await sim.market(M)
    sim.faults.add(Fault(kind='stall', stream='trades', seconds=0.3, count=1))
    async with market.trades_stream() as trades:
      first = await market.place_order(IOC)
      second = await market.place_order({**IOC, 'qty': Decimal('0.2')})
      start = time.monotonic()
      got = [await asyncio.wait_for(anext(aiter(trades)), 1) for _ in range(2)]
      assert time.monotonic() - start >= 0.2
    assert [t.order_id for t in got] == [first.id, second.id]


async def test_trades_lag_keeps_order():
  """Every fill arrives `seconds` late, in order."""
  async with venue() as sim:
    market = await sim.market(M)
    sim.faults.add(Fault(kind='trades_lag', seconds=0.2))
    async with market.trades_stream() as trades:
      orders = [(await market.place_order(IOC)).id for _ in range(3)]
      start = time.monotonic()
      got: list[Trade] = [
        await asyncio.wait_for(anext(aiter(trades)), 1) for _ in range(3)
      ]
      assert time.monotonic() - start >= 0.15
    assert [t.order_id for t in got] == orders


async def test_drops_fail_the_subscription():
  """A drop fails the stream with `NetworkError`; fills until the next subscription never reach it."""
  async with venue() as sim:
    market = await sim.market(M)
    sim.faults.add(Fault(kind='drop', stream='trades', count=1))
    async with market.trades_stream() as trades:
      lost = await market.place_order(IOC)
      with pytest.raises(NetworkError):
        await asyncio.wait_for(anext(aiter(trades)), 1)
    async with market.trades_stream() as trades:
      kept = await market.place_order(IOC)
      trade = await asyncio.wait_for(anext(aiter(trades)), 1)
    assert trade.order_id == kept.id != lost.id
    sim.faults.add(Fault(kind='drop', stream='depth', count=1))
    async with market.depth_stream() as books:
      with pytest.raises(NetworkError):
        while True:
          await asyncio.wait_for(anext(aiter(books)), 1)


async def test_read_lag_answers_an_old_value():
  """`read_lag` on `delta` answers the position of `seconds` ago; other reads stay current."""
  async with venue() as sim:
    market = await sim.perp_market(M)
    await asyncio.sleep(0.1)
    sim.faults.add(Fault(kind='read_lag', method='delta', seconds=0.5))
    await market.place_order(IOC)
    assert await market.delta() == 0
    assert (await market.position()).size == Decimal('0.1')
    await asyncio.sleep(0.6)
    assert await market.delta() == Decimal('0.1')


async def test_outage_fails_calls_and_streams():
  """An outage raises on every call without applying it, and fails streams and new subscriptions."""
  async with venue() as sim:
    market = await sim.market(M)
    async with market.depth_stream() as books:
      await anext(aiter(books))
      with sim.faults.active(Fault(kind='outage', account='a')):
        with pytest.raises(NetworkError):
          await market.place_order(QUOTE)
        with pytest.raises(NetworkError):
          while True:
            await asyncio.wait_for(anext(aiter(books)), 1)
        with pytest.raises(NetworkError):
          async with market.trades_stream():
            pass
    assert placed(sim) == []
    await market.place_order(QUOTE)


async def test_scope_count_start_and_duration():
  """Faults apply only in scope, at most `count` times, from `start` for `duration`."""
  async with venue(accounts={'a': {}, 'b': {}}) as sim:
    a, b = await sim.market(M), await sim.market('b:perp:BTC')
    sim.faults.add(Fault(kind='reject', account='b', count=1))
    await a.place_order(QUOTE)
    with pytest.raises(OrderRejected):
      await b.place_order(QUOTE)
    await b.place_order(QUOTE)
    sim.faults.add(Fault(kind='reject', start=0.2, duration=0.2))
    await a.place_order(QUOTE)
    await asyncio.sleep(0.25)
    with pytest.raises(OrderRejected):
      await a.place_order(QUOTE)
    await asyncio.sleep(0.2)
    await a.place_order(QUOTE)


async def test_faults_from_config():
  """`[[sim.faults]]` entries are active from the start."""
  faults = [
    {'kind': 'reject', 'account': 'a', 'method': 'place_order', 'probability': 1.0}
  ]
  async with venue(faults=faults) as sim:
    market = await sim.market(M)
    with pytest.raises(OrderRejected):
      await market.place_order(QUOTE)
    assert [e.kind for e in sim.events if isinstance(e, FaultApplied)] == ['reject']


async def test_account_latency_splits_around_the_call():
  """The account's latency passes half before the call applies and half before it answers."""
  async with venue(accounts={'a': {'latency': 0.2}}) as sim:
    market = await sim.market(M)
    async with market.trades_stream() as trades:
      start = time.monotonic()
      call = asyncio.create_task(market.place_order(IOC))
      await asyncio.wait_for(anext(aiter(trades)), 1)
      applied = time.monotonic() - start
      await call
      answered = time.monotonic() - start
    assert 0.08 <= applied < 0.18 <= answered
    assert [e for e in sim.events if isinstance(e, Fill)]


async def test_confirm_without_a_final_read_answers_none():
  """Without `reports_fill`, reads failing until the deadline confirm nothing: the order is placed, its fill unknown."""
  async with venue(accounts={'a': {'reports_fill': False}}) as sim:
    market = await sim.market(M)
    with sim.faults.active(Fault(kind='outage', method='query_order')):
      response = await market.place_order(IOC, confirm=timedelta(milliseconds=200))
    assert response.filled_qty is None
    assert len(placed(sim)) == 1
    state = await market.query_order(response.id)
    assert state is not None and state.filled_qty == Decimal('0.1')


async def test_confirm_keeps_placement_faults():
  """`confirm` doesn't hide a placement fault: an ambiguous placement still raises, a partial one confirms its fraction."""
  async with venue() as sim:
    market = await sim.market(M)
    with sim.faults.active(Fault(kind='ambiguous', applied='yes')):
      with pytest.raises(NetworkError):
        await market.place_order(IOC, confirm=timedelta(seconds=1))
    with sim.faults.active(Fault(kind='partial', fraction=Decimal('0.3'))):
      response = await market.place_order(
        {**IOC, 'qty': Decimal('1')}, confirm=timedelta(seconds=1)
      )
    assert response.filled_qty == Decimal('0.3')
