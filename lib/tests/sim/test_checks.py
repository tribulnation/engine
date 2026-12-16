"""Venue-level checks, each passing and failing, over hand-written samples and events."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal

from tribulnation.sdk.market import OrderState

from tribulnation.engine.sim.book import Side
from tribulnation.engine.sim.checks import (
  Group,
  Recorder,
  Sample,
  exposure_settles,
  no_overshoot,
  no_resting_orders,
  no_rule_violations,
  no_self_trades,
  within_limits,
)
from tribulnation.engine.sim.events import (
  Cancelled,
  Event,
  Fill,
  Placed,
  RuleViolation,
  SelfTrade,
)

A, B = 'a:perp:BTC', 'b:perp:BTC'
PAIR = {
  'pair': Group(markets={A: Decimal(1), B: Decimal(1)}, tolerance=Decimal('0.01'))
}


@dataclass
class FakeVenue:
  """Events and current orders set by the test."""

  events: list[Event] = field(default_factory=list[Event])
  market_ids: list[str] = field(default_factory=lambda: [A, B])
  orders: dict[str, list[OrderState]] = field(
    default_factory=dict[str, list[OrderState]]
  )

  def exposure(self, market: str, /) -> Decimal:
    return Decimal(0)

  def resting(self, market: str, /) -> list[OrderState]:
    return self.orders.get(market, [])


def recorder(
  *samples: tuple[float, str, str], venue: FakeVenue | None = None
) -> Recorder:
  """A recorder with samples `(time, position of A, position of B)`."""
  rec = Recorder(venue or FakeVenue())
  rec.samples = [Sample(t, {A: Decimal(a), B: Decimal(b)}, {}) for t, a, b in samples]
  return rec


def fill(
  t: float,
  market: str,
  side: Side,
  qty: str,
  position: str,
  *,
  maker: bool,
  order: str = 'o1',
) -> Fill:
  """A fill at time `t` leaving `position`."""
  return Fill(
    time=t,
    executed=datetime.now(timezone.utc),
    trade_id=f't{t}',
    account=market.split(':')[0],
    market=market,
    order_id=order,
    client_id=None,
    side=side,
    qty=Decimal(qty),
    price=Decimal(60000),
    maker=maker,
    fee=Decimal(0),
    counterparty=None,
    position=Decimal(position),
  )


def test_exposure_settles():
  """An excursion ending within `within` passes; a longer one, or one still open at the end, fails."""
  quick = recorder((0, '0', '0'), (1, '1', '0'), (1.5, '1', '-1'), (3, '1', '-1'))
  assert exposure_settles(quick, PAIR, within=1) == []
  slow = recorder((0, '0', '0'), (1, '1', '0'), (3, '1', '-1'))
  [violation] = exposure_settles(slow, PAIR, within=1)
  assert 'pair: net off target for 2.00s from t+1.00s' in violation
  stuck = recorder((0, '0', '0'), (1, '1', '0'), (3, '1', '0'))
  [violation] = exposure_settles(stuck, PAIR, within=1)
  assert 'still off target' in violation


def test_no_overshoot():
  """A hedge back to the target passes, and so does a new maker fill the other way; a second hedge fails."""
  venue = FakeVenue()
  rec = recorder((0, '0', '0'), venue=venue)
  venue.events = [
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, B, 1, '1', '1', maker=False),
    fill(3, A, 1, '2', '1', maker=True),
    fill(4, B, -1, '1', '0', maker=False),
  ]
  assert no_overshoot(rec, PAIR) == []
  venue.events = [
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, B, 1, '1', '1', maker=False),
    fill(3, B, 1, '1', '2', maker=False),
  ]
  [violation] = no_overshoot(rec, PAIR)
  assert 'taker fill t3 on b:perp:BTC' in violation
  venue.events = [
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, B, 1, '2', '2', maker=False),
  ]
  assert len(no_overshoot(rec, PAIR)) == 1


def test_no_overshoot_allows_a_maker_fill_countering_an_in_flight_hedge():
  """A maker fill against an open excursion is new exposure: the hedge landing after it may flip the net that far, no further."""
  venue = FakeVenue()
  rec = recorder((0, '0', '0'), venue=venue)
  venue.events = [  # maker sells 1, buys 0.98 back while the hedge is in flight, hedge buys 1
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, A, 1, '0.98', '-0.02', maker=True),
    fill(3, B, 1, '1', '1', maker=False),
  ]
  assert no_overshoot(rec, PAIR) == []
  venue.events = [  # the counter-fill was small: a second hedge after it is still one too many
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, A, 1, '0.05', '-0.95', maker=True),
    fill(3, B, 1, '0.95', '0.95', maker=False),
    fill(4, B, 1, '1', '1.95', maker=False),
  ]
  [violation] = no_overshoot(rec, PAIR)
  assert 'taker fill t4 on b:perp:BTC' in violation
  venue.events = [  # a taker flip bigger than the counter-fill plus the tolerance
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, A, 1, '0.5', '-0.5', maker=True),
    fill(3, B, 1, '1.2', '1.2', maker=False),
  ]
  assert len(no_overshoot(rec, PAIR)) == 1


def test_no_overshoot_still_catches_a_second_hedge_after_an_allowed_flip():
  """The allowance covers the counter-fill only: what lands after it, churn netting to nothing, or a counter already re-hedged, still fails."""
  venue = FakeVenue()
  rec = recorder((0, '0', '0'), venue=venue)
  venue.events = [  # the flip is allowed, then a retried route lands on top of it
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, A, 1, '0.98', '-0.02', maker=True),
    fill(3, B, 1, '1', '0.98', maker=False),
    fill(4, B, 1, '1', '1.98', maker=False),
  ]
  [violation] = no_overshoot(rec, PAIR)
  assert 'taker fill t4 on b:perp:BTC' in violation
  venue.events = [  # the maker churns both ways: no net counter, so no allowance
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, A, 1, '0.5', '-0.5', maker=True),
    fill(3, A, -1, '0.5', '-1', maker=True),
    fill(4, B, 1, '1', '1', maker=False),
    fill(5, B, 1, '1', '2', maker=False),
  ]
  [violation] = no_overshoot(rec, PAIR)
  assert 'taker fill t5 on b:perp:BTC' in violation
  venue.events = [  # the counter is re-hedged during the excursion: it allows nothing more
    fill(1, A, -1, '1', '-1', maker=True),
    fill(2, A, 1, '0.5', '-0.5', maker=True),
    fill(3, B, -1, '0.5', '-0.5', maker=False),
    fill(4, B, 1, '1', '0.5', maker=False),
    fill(5, B, 1, '0.5', '1', maker=False),
  ]
  [violation] = no_overshoot(rec, PAIR)
  assert 'taker fill t5 on b:perp:BTC' in violation


def test_within_limits():
  """Growth beyond a limit fails; shrinking from outside the limits passes."""
  venue = FakeVenue(
    events=[fill(1, A, 1, '1', '1', maker=True), fill(2, B, -1, '1', '2', maker=False)]
  )
  limits = {A: (Decimal(1), Decimal(1)), B: (Decimal(0), Decimal(0))}
  assert within_limits(venue, limits) == []
  venue.events.append(fill(3, A, 1, '0.5', '1.5', maker=False, order='o9'))
  [violation] = within_limits(venue, limits)
  assert 'a:perp:BTC: fill t3' in violation and 'order o9' in violation


def test_within_limits_flags_a_fill_crossing_zero_past_the_other_limit():
  """A fill that flips the position's sign fails outside the limits, though the size shrank."""
  wide, closing = (Decimal(1), Decimal('0.5')), (Decimal(0), Decimal(0))
  flips = FakeVenue(events=[fill(1, A, -1, '1.75', '-0.85', maker=False)])
  assert len(within_limits(flips, {A: wide})) == 1  # +0.9 to -0.85
  over = FakeVenue(events=[fill(1, B, -1, '1.5', '-0.5', maker=False)])
  assert len(within_limits(over, {B: closing})) == 1  # +1 to -0.5, close only
  back = FakeVenue(events=[fill(1, B, 1, '1', '-1', maker=False)])
  assert within_limits(back, {B: closing}) == []  # -2 to -1


def test_no_self_trades():
  """Any `SelfTrade` event is a violation."""
  venue = FakeVenue()
  assert no_self_trades(venue) == []
  venue.events.append(
    SelfTrade(
      time=1,
      account='a',
      market=A,
      taker_order='a-2',
      maker_order='a-1',
      qty=Decimal(1),
      price=Decimal(60000),
    )
  )
  assert no_self_trades(venue) == [
    'a:perp:BTC: order a-2 traded 1 at 60000 against own order a-1'
  ]


def test_no_rule_violations():
  """Any `RuleViolation` event is a violation."""
  venue = FakeVenue()
  assert no_rule_violations(venue) == []
  venue.events.append(
    RuleViolation(time=1, account='a', market=A, client_id='c', rule='tick')
  )
  assert no_rule_violations(venue) == ['a:perp:BTC: order c: tick']


def placed(
  t: float, order: str, qty: str = '1', *, account: str = 'a', ioc: bool = False
) -> Placed:
  """A placement at `t`."""
  return Placed(
    time=t,
    account=account,
    market=f'{account}:perp:BTC',
    order_id=order,
    client_id=None,
    side=1,
    price=Decimal(59000),
    qty=Decimal(qty),
    type='LIMIT',
    ioc=ioc,
  )


def test_no_resting_orders_now_and_after():
  """Now: the venue's open orders; with `after`: orders active at that time or placed later."""
  venue = FakeVenue()
  assert no_resting_orders(venue) == []
  venue.orders[A] = [
    OrderState(
      id='a-1', price=Decimal(1), qty=Decimal(1), filled_qty=Decimal(0), active=True
    )
  ]
  assert len(no_resting_orders(venue)) == 1
  assert no_resting_orders(venue, ['b']) == []
  venue.events = [
    placed(1, 'a-1'),
    Cancelled(
      time=2,
      account='a',
      market=A,
      order_id='a-1',
      client_id=None,
      remaining=Decimal(1),
    ),
    placed(3, 'a-2', '0.5'),
    fill(4, A, 1, '0.5', '0.5', maker=True, order='a-2'),
    placed(5, 'a-3', ioc=True),
  ]
  assert no_resting_orders(venue, after=6) == []
  venue.events.append(placed(7, 'a-4'))
  [late] = no_resting_orders(venue, after=6)
  assert 'order a-4' in late
  venue.events.append(placed(5.5, 'b-1', account='b'))
  assert len(no_resting_orders(venue, after=6)) == 2
  assert len(no_resting_orders(venue, ['a'], after=6)) == 1
