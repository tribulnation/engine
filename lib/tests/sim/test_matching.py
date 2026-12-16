"""The matching engine alone: IOC walks, resting fills, post-only, rules, margin, self-trades and the ledger."""

from typing_extensions import Sequence
from decimal import Decimal

import pytest

from tribulnation.sdk import OrderNotFound, OrderRejected

from tribulnation.engine.sim.events import (
  Cancelled,
  Fill,
  Placed,
  Rejected,
  RuleViolation,
  SelfTrade,
)
from tribulnation.engine.sim.ledger import Ledger

from sim_helpers import exchange

M = 'a:perp:BTC'


def fills(events: Sequence[object]) -> list[Fill]:
  """The fills among `events`."""
  return [e for e in events if isinstance(e, Fill)]


def test_crowd_book_around_mid():
  """Best bid and ask sit `half_spread` around the mid, rounded away from it, then step out."""
  book = exchange().book(M)
  assert book.bids[0].price == Decimal('59994.0')
  assert book.asks[0].price == Decimal('60006.0')
  assert [e.price for e in book.bids] == sorted(
    (e.price for e in book.bids), reverse=True
  )
  assert len(book.bids) == len(book.asks) == 5


def test_ioc_walks_levels_up_to_its_limit():
  """A MARKET order fills level by level at each level's price, as taker, and never past its limit."""
  ex = exchange()
  asks = ex.book(M).asks
  qty = asks[0].qty + asks[1].qty + Decimal('5')
  response = ex.place(M, {'type': 'MARKET', 'qty': qty, 'price': asks[1].price})
  assert response.filled_qty == asks[0].qty + asks[1].qty
  taker = fills(ex.events)
  assert [(f.price, f.qty, f.maker) for f in taker] == [
    (asks[0].price, asks[0].qty, False),
    (asks[1].price, asks[1].qty, False),
  ]
  assert taker[0].fee == asks[0].price * asks[0].qty * Decimal('0.0005')
  assert isinstance(ex.events[-1], Cancelled) and ex.events[-1].remaining == Decimal(
    '5'
  )
  assert ex.open_orders(M) == []
  assert ex.position(M).size == response.filled_qty
  assert ex.book(M).asks[0].price == asks[2].price, (
    'consumed levels stay gone until the next tick'
  )


def test_limit_with_ioc_flag_does_not_rest():
  """A LIMIT marked immediate behaves like a MARKET: the rest is cancelled."""
  ex = exchange()
  best = ex.book(M).asks[0]
  response = ex.place(
    M, {'type': 'LIMIT', 'qty': best.qty + 1, 'price': best.price}, ioc=True
  )
  assert response.filled_qty == best.qty
  assert ex.open_orders(M) == []


def test_crossing_limit_fills_then_rests():
  """A plain LIMIT that crosses takes what it reaches and rests the remainder at its price."""
  ex = exchange()
  best = ex.book(M).asks[0]
  response = ex.place(M, {'type': 'LIMIT', 'qty': best.qty + 1, 'price': best.price})
  assert response.filled_qty == best.qty
  [resting] = ex.open_orders(M)
  assert (resting.price, resting.qty, resting.filled_qty) == (
    best.price,
    best.qty + 1,
    best.qty,
  )
  assert ex.book(M).bids[0].price == best.price


def test_partial_fraction_caps_immediate_orders_only():
  """The `partial` fault's fraction caps what an IOC fills; a resting order ignores it."""
  ex = exchange()
  response = ex.place(
    M,
    {'type': 'MARKET', 'qty': Decimal('0.2'), 'price': Decimal('60100')},
    fraction=Decimal('0.5'),
  )
  assert response.filled_qty == Decimal('0.1')
  rest = ex.place(
    M,
    {'type': 'LIMIT', 'qty': Decimal('0.2'), 'price': Decimal('59000')},
    fraction=Decimal('0.5'),
  )
  state = ex.query(M, rest.id)
  assert state is not None and state.qty == Decimal('0.2')


def test_post_only_crossing_is_rejected():
  """POST_ONLY at or through the crowd's opposite best, or our own opposite order, is refused."""
  ex = exchange()
  with pytest.raises(OrderRejected, match='post-only'):
    ex.place(
      M, {'type': 'POST_ONLY', 'qty': Decimal('0.1'), 'price': Decimal('60006.0')}
    )
  ex.place(
    M, {'type': 'POST_ONLY', 'qty': Decimal('-0.1'), 'price': Decimal('60000.0')}
  )
  with pytest.raises(OrderRejected, match='post-only'):
    ex.place(
      M, {'type': 'POST_ONLY', 'qty': Decimal('0.1'), 'price': Decimal('60000.0')}
    )
  assert sum(isinstance(e, Rejected) for e in ex.events) == 2
  assert sum(isinstance(e, Placed) for e in ex.events) == 1
  ex.place(M, {'type': 'POST_ONLY', 'qty': Decimal('0.1'), 'price': Decimal('59999.9')})
  assert len(ex.open_orders(M)) == 2


def test_crowd_through_fills_resting_order_completely():
  """When the crowd's opposite best passes a resting order, it fills completely at its own price, as maker."""
  ex = exchange()
  placed = ex.place(
    M,
    {
      'type': 'POST_ONLY',
      'qty': Decimal('0.5'),
      'price': Decimal('60000.0'),
      'client_order_id': 'q1',
    },
  )
  ex.tick({'BTC': Decimal('59900')})
  [fill] = fills(ex.events)
  assert (fill.order_id, fill.client_id, fill.qty, fill.price, fill.maker) == (
    placed.id,
    'q1',
    Decimal('0.5'),
    Decimal('60000.0'),
    True,
  )
  assert fill.fee == Decimal('60000.0') * Decimal('0.5') * Decimal('0.0002')
  state = ex.query(M, placed.id)
  assert state is not None and not state.active and state.filled_qty == Decimal('0.5')


def test_crowd_touch_fills_a_share_and_keeps_the_book_uncrossed():
  """When the crowd's opposite best equals a resting price, `touch_fill` of it fills per tick."""
  ex = exchange()
  ex.place(M, {'type': 'POST_ONLY', 'qty': Decimal('-1'), 'price': Decimal('60000.0')})
  ex.tick({'BTC': Decimal('60006.001')})
  [fill] = fills(ex.events)
  assert (fill.side, fill.qty, fill.price) == (-1, Decimal('0.3'), Decimal('60000.0'))
  [resting] = ex.open_orders(M)
  assert resting.qty - resting.filled_qty == Decimal('-0.7')
  book = ex.book(M)
  assert book.asks[0].price == Decimal('60000.0')
  assert book.bids[0].price < book.asks[0].price


@pytest.mark.parametrize(
  ('order', 'rule'),
  [
    ({'qty': Decimal('0.1'), 'price': Decimal('59000.05')}, 'tick'),
    ({'qty': Decimal('0.0015'), 'price': Decimal('59000')}, 'step'),
    ({'qty': Decimal('0.001'), 'price': Decimal('59000')}, 'minimum 0.002'),
    ({'qty': Decimal('0.002'), 'price': Decimal('100')}, 'value'),
  ],
)
def test_rule_violations_are_rejected_and_recorded(
  order: dict[str, Decimal], rule: str
):
  """Off-tick prices, off-step sizes, sizes or notionals below the minimum are refused, with a `RuleViolation`."""
  ex = exchange(min_qty='0.002', min_value='10')
  with pytest.raises(OrderRejected, match=rule):
    ex.place(M, {'type': 'LIMIT', 'client_order_id': 'c1', **order})  # type: ignore[typeddict-item]
  [violation] = [e for e in ex.events if isinstance(e, RuleViolation)]
  assert violation.client_id == 'c1' and rule in violation.rule
  assert ex.open_orders(M) == []


def test_margin_refuses_opening_orders_beyond_free_collateral():
  """An order whose opening part needs more than free collateral is refused; a closing one never is."""
  ex = exchange()
  ex.accounts['a'].cash = Decimal(100)
  with pytest.raises(OrderRejected, match='insufficient margin'):
    ex.place(M, {'type': 'LIMIT', 'qty': Decimal('0.1'), 'price': Decimal('59000')})
  ex.set_position(M, Decimal(1))
  assert ex.free('a') < 0
  ex.place(M, {'type': 'LIMIT', 'qty': Decimal('-1'), 'price': Decimal('61000')})
  assert len(ex.open_orders(M)) == 1


def test_resting_orders_hold_collateral():
  """Free collateral drops by the opening part of resting orders over the leverage."""
  ex = exchange()
  before = ex.collateral('a')
  ex.place(M, {'type': 'LIMIT', 'qty': Decimal('1'), 'price': Decimal('50000')})
  after = ex.collateral('a')
  assert after.equity == before.equity
  assert before.free_collateral - after.free_collateral == Decimal(5000)


def test_self_trade_executes_and_is_recorded():
  """A taker reaching its own account's resting order trades with it, and a `SelfTrade` is logged."""
  ex = exchange()
  maker = ex.place(
    M, {'type': 'POST_ONLY', 'qty': Decimal('-0.1'), 'price': Decimal('60000.0')}
  )
  taker = ex.place(
    M, {'type': 'MARKET', 'qty': Decimal('0.1'), 'price': Decimal('60000.0')}
  )
  [trade] = [e for e in ex.events if isinstance(e, SelfTrade)]
  assert (trade.taker_order, trade.maker_order, trade.qty) == (
    taker.id,
    maker.id,
    Decimal('0.1'),
  )
  assert {(f.order_id, f.maker, f.counterparty) for f in fills(ex.events)} == {
    (taker.id, False, 'a'),
    (maker.id, True, 'a'),
  }
  assert ex.position(M).size == 0


def test_own_orders_trade_before_the_crowd_at_their_price():
  """At one price resting orders are ahead of the crowd: an IOC reaching our own ask trades with it, however much crowd shares the level."""
  ex = exchange()
  ask = ex.market(M).crowd.best(-1)
  assert ask is not None
  maker = ex.place(M, {'type': 'POST_ONLY', 'qty': Decimal('-0.1'), 'price': ask})
  ex.place(M, {'type': 'MARKET', 'qty': Decimal('0.1'), 'price': ask})
  [trade] = [e for e in ex.events if isinstance(e, SelfTrade)]
  assert (trade.maker_order, trade.qty) == (maker.id, Decimal('0.1'))


def test_cancel_and_query():
  """Cancel an active order; a second cancel is `OrderNotFound`; finished orders stay queryable."""
  ex = exchange()
  placed = ex.place(
    M, {'type': 'LIMIT', 'qty': Decimal('0.1'), 'price': Decimal('59000')}
  )
  ex.cancel(M, placed.id)
  with pytest.raises(OrderNotFound):
    ex.cancel(M, placed.id)
  state = ex.query(M, placed.id)
  assert state is not None and not state.active
  assert ex.query(M, 'nope') is None
  assert placed.id.startswith('a-')


def test_ledger_realizes_on_reduction_and_flips():
  """Average entry while adding; realized PnL on the closed part; a flip enters at the fill price."""
  ledger = Ledger()
  assert ledger.apply(Decimal(1), Decimal(100)) == 0
  assert ledger.apply(Decimal(1), Decimal(110)) == 0
  assert ledger.entry == Decimal(105)
  assert ledger.apply(Decimal(-3), Decimal(120)) == Decimal(30)
  assert (ledger.size, ledger.entry) == (Decimal(-1), Decimal(120))


def test_fills_move_cash_by_realized_pnl_and_fees():
  """Cash is the balance plus realized PnL minus fees."""
  ex = exchange()
  buy = ex.place(
    M, {'type': 'MARKET', 'qty': Decimal('0.1'), 'price': Decimal('60100')}
  )
  sell = ex.place(
    M, {'type': 'MARKET', 'qty': Decimal('-0.1'), 'price': Decimal('59900')}
  )
  assert buy.filled_qty == sell.filled_qty == Decimal('0.1')
  [b, s] = fills(ex.events)
  expected = Decimal(100_000) + (s.price - b.price) * Decimal('0.1') - b.fee - s.fee
  assert ex.accounts['a'].cash == expected
