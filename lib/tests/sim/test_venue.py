"""The SDK surface of the sim: ids, reads, batches through the SDK base helpers, streams and IOCs."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import asyncio

import pytest

from tribulnation.sdk import OrderNotFound, OrderRejected
from tribulnation.sdk.market import Order, OrderResponse, PerpMarket

from tribulnation.engine.sim import Fault, SimMarkets

from sim_helpers import config

pytestmark = pytest.mark.asyncio


async def test_ids_and_routing():
  """Markets resolve by canonical id, by the default exchange, and report their account and venue."""
  async with SimMarkets(
    config(accounts={'a': {}, 'b': {'venue_id': 'aster_testnet'}})
  ) as sim:
    assert sorted(await sim.venues()) == ['a', 'b']
    market = await sim.market('a:perp:BTC')
    assert isinstance(market, PerpMarket)
    assert (market.id, market.venue_id, market.kind) == (
      'a:perp:BTC',
      'hyperliquid_testnet',
      'perp',
    )
    assert (await sim.market('a::BTC')).id == 'a:perp:BTC'
    assert (await sim.market('b:perp:BTC')).venue_id == 'aster_testnet'
    assert await (await sim.perp_exchange('a:perp')).markets() == ['BTC']
    with pytest.raises(ValueError):
      await sim.market('a:perp:ETH')
    with pytest.raises(ValueError):
      await sim.venue('zzz')


async def test_rules_fees_and_collateral():
  """Rules carry the account's quote asset; collateral resolves by id and via the market."""
  async with SimMarkets(
    config(accounts={'a': {'quote': 'USDT', 'leverage': '5'}})
  ) as sim:
    market = await sim.perp_market('a:perp:BTC')
    rules = await market.rules()
    assert (rules.fee_asset, rules.tick_size, rules.step_size, rules.api) == (
      'USDT',
      Decimal('0.1'),
      Decimal('0.001'),
      True,
    )
    fees = await market.fees()
    assert (fees.maker_buy, fees.taker_sell) == (Decimal('0.0002'), Decimal('0.0005'))
    assert await market.collateral_id() == 'a:perp'
    pool = await sim.collateral('a:perp')
    assert pool.equity == pool.free_collateral == Decimal(100_000)
    assert (await market.leverage()) == Decimal(5)
    hold = await market.hold(qty=Decimal(1), price=Decimal(50_000))
    assert (hold.collateral_id, hold.amount) == ('a:perp', Decimal(10_000))
    assert (await market.perp_collateral()).equity == Decimal(100_000)


async def test_batches_through_the_sdk_shapes():
  """`place_orders` answers per order; `replace_orders` gives new ids; `cancel_open_orders` empties the book."""
  async with SimMarkets(config(accounts={'a': {}})) as sim:
    market = await sim.market('a:perp:BTC')
    results = await market.place_orders([
      {
        'type': 'POST_ONLY',
        'qty': Decimal('0.1'),
        'price': Decimal('59000'),
        'client_order_id': 'b1',
      },
      {'type': 'POST_ONLY', 'qty': Decimal('0.1'), 'price': Decimal('61000')},
    ])
    first, second = results
    assert isinstance(first, OrderResponse)
    assert isinstance(second, OrderRejected)
    replaced = await market.replace_orders([
      (
        first.id,
        {'type': 'POST_ONLY', 'qty': Decimal('0.2'), 'price': Decimal('59100')},
      ),
      (
        'a-999',
        {'type': 'POST_ONLY', 'qty': Decimal('0.2'), 'price': Decimal('59200')},
      ),
    ])
    new, other = replaced
    assert isinstance(new, OrderResponse) and isinstance(other, OrderResponse)
    assert {o.price for o in await market.open_orders()} == {
      Decimal('59100'),
      Decimal('59200'),
    }
    assert new.id != first.id
    state = await market.query_order(first.id)
    assert state is not None and not state.active
    with pytest.raises(OrderNotFound):
      await market.cancel_orders([new.id, 'a-999'])
    assert [o.id for o in await market.open_orders()] == [other.id]
    await market.cancel_open_orders()
    assert await market.open_orders() == []
    assert sim.resting('a:perp:BTC') == []


async def test_depth_stream_first_book_then_changes():
  """A subscriber gets the current book at once, then a new one when an order changes it."""
  async with SimMarkets(config(accounts={'a': {}}, tick=5)) as sim:
    market = await sim.market('a:perp:BTC')
    async with market.depth_stream(levels=2) as books:
      first = await anext(aiter(books))
      assert len(first.bids) == 2 and first.time is not None
      await market.place_order({
        'type': 'POST_ONLY',
        'qty': Decimal('0.3'),
        'price': Decimal('60000.0'),
      })
      second = await asyncio.wait_for(anext(aiter(books)), 1)
      assert second.bids[0].price == Decimal('60000.0')


async def test_trades_stream_echoes_client_ids():
  """Fills reach the trades stream signed, with the order's id and client id, maker flag and fee in the quote."""
  async with SimMarkets(config(accounts={'a': {}})) as sim:
    market = await sim.market('a:perp:BTC')
    async with market.trades_stream() as trades:
      placed = await market.place_order({
        'type': 'POST_ONLY',
        'qty': Decimal('-0.2'),
        'price': Decimal('60003.0'),
        'client_order_id': 'm1',
      })
      sim.set_mid('BTC', Decimal('60100'))
      trade = await asyncio.wait_for(anext(aiter(trades)), 1)
    assert (trade.order_id, trade.client_order_id, trade.qty, trade.maker) == (
      placed.id,
      'm1',
      Decimal('-0.2'),
      True,
    )
    assert trade.fee is not None and trade.fee.asset == 'USDC'
    assert sim.exposure('a:perp:BTC') == Decimal('-0.2')
    assert await market.delta() == Decimal('-0.2')


async def test_ioc_reports_its_fill_and_finishes():
  """An immediate order answers its filled size, and `query_order` shows it done."""
  async with SimMarkets(config(accounts={'a': {}})) as sim:
    market = await sim.market('a:perp:BTC')
    response = await market.place_order({
      'type': 'MARKET',
      'qty': Decimal('-0.1'),
      'price': Decimal('59000'),
    })
    assert response.filled_qty == Decimal('0.1')
    state = await market.query_order(response.id)
    assert (
      state is not None and not state.active and state.filled_qty == Decimal('-0.1')
    )


async def test_trades_history_returns_the_fills_in_the_window():
  """`trades_history` reads back the account's fills on the market, oldest first, within `[start, end)`; another account's fills stay out."""
  async with SimMarkets(config(accounts={'a': {}, 'b': {}})) as sim:
    market = await sim.market('a:perp:BTC')
    other = await sim.market('b:perp:BTC')
    before = datetime.now(timezone.utc)
    assert await market.trades_history(before, before + timedelta(hours=1)) == []
    buy: Order = {'type': 'MARKET', 'qty': Decimal('0.1'), 'price': Decimal('61000')}
    first = await market.place_order(buy)
    await other.place_order(buy)
    second = await market.place_order({
      'type': 'MARKET',
      'qty': Decimal('-0.1'),
      'price': Decimal('59000'),
    })
    after = datetime.now(timezone.utc) + timedelta(seconds=1)

    trades = await market.trades_history(before, after)
    assert [(t.order_id, t.qty) for t in trades] == [
      (first.id, Decimal('0.1')),
      (second.id, Decimal('-0.1')),
    ]
    assert await market.trades_history(after, after + timedelta(hours=1)) == []


async def test_an_account_may_answer_without_fills_and_stream_fewer_ids():
  """`reports_fill = false` answers the id only (the fill is read back); `trade_ids` limits the ids a fill names."""
  accounts = {'a': {'reports_fill': False, 'trade_ids': 'order'}}
  async with SimMarkets(config(accounts=accounts)) as sim:
    market = await sim.market('a:perp:BTC')
    async with market.trades_stream() as trades:
      response = await market.place_order({
        'type': 'MARKET',
        'qty': Decimal('0.1'),
        'price': Decimal('61000'),
        'client_order_id': 'c1',
      })
      trade = await asyncio.wait_for(anext(aiter(trades)), 1)
    assert response.filled_qty is None
    state = await market.query_order(response.id)
    assert state is not None and state.filled_qty == Decimal('0.1')
    assert (trade.order_id, trade.client_order_id) == (response.id, None)


async def test_confirm_answers_an_immediate_order_from_its_placement():
  """Sim markets confirm; with `reports_fill` an immediate order's fill is final at once: no read back, which fails here."""
  async with SimMarkets(config(accounts={'a': {}})) as sim:
    market = await sim.market('a:perp:BTC')
    assert market.confirms_orders()
    sim.faults.add(Fault(kind='outage', method='query_order'))
    response = await sim.place_order(
      'a:perp:BTC',
      {'type': 'MARKET', 'qty': Decimal('-0.1'), 'price': Decimal('59000')},
      confirm=timedelta(seconds=1),
    )
    assert response.filled_qty == Decimal('0.1')


async def test_confirm_reads_back_the_fill_without_reports_fill():
  """Without `reports_fill`, `confirm` reads the immediate order back and returns its definitive fill."""
  async with SimMarkets(config(accounts={'a': {'reports_fill': False}})) as sim:
    market = await sim.market('a:perp:BTC')
    response = await market.place_order(
      {'type': 'MARKET', 'qty': Decimal('0.1'), 'price': Decimal('61000')},
      confirm=timedelta(seconds=1),
    )
    assert response.filled_qty == Decimal('0.1')
    unconfirmed = await market.place_order({
      'type': 'MARKET',
      'qty': Decimal('0.1'),
      'price': Decimal('61000'),
    })
    assert unconfirmed.filled_qty is None


async def test_confirm_never_fills_a_market_order_beyond_its_price():
  """A `MARKET` whose price doesn't reach the book is confirmed done with nothing filled."""
  async with SimMarkets(config(accounts={'a': {'reports_fill': False}})) as sim:
    market = await sim.market('a:perp:BTC')
    response = await market.place_order(
      {'type': 'MARKET', 'qty': Decimal('0.1'), 'price': Decimal('59000')},
      confirm=timedelta(seconds=1),
    )
    assert response.filled_qty == Decimal('0')
    assert await market.open_orders() == []
    assert sim.exposure('a:perp:BTC') == Decimal('0')


async def test_confirm_batches_and_leaves_a_resting_order_unknown():
  """`place_orders(confirm=)` confirms each order; one still resting at the deadline answers `None`."""
  async with SimMarkets(config(accounts={'a': {}})) as sim:
    market = await sim.market('a:perp:BTC')
    results = await sim.place_orders(
      'a:perp:BTC',
      [
        {'type': 'MARKET', 'qty': Decimal('0.1'), 'price': Decimal('61000')},
        {'type': 'POST_ONLY', 'qty': Decimal('0.1'), 'price': Decimal('59000')},
      ],
      confirm=timedelta(milliseconds=100),
    )
    filled, resting = results
    assert isinstance(filled, OrderResponse) and filled.filled_qty == Decimal('0.1')
    assert isinstance(resting, OrderResponse) and resting.filled_qty is None
    assert [o.id for o in await market.open_orders()] == [resting.id]
