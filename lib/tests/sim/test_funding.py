"""Funding in the sim: config validation, settlement amounts, timing and sign, and the SDK funding reads."""

from typing_extensions import Any
from datetime import timedelta
from decimal import Decimal

import pydantic
import pytest

from tribulnation.engine.sim import SimConfig, SimMarkets
from tribulnation.engine.sim.config import (
  ConstantFunding,
  MarketConfig,
  ProcessFunding,
  ScheduledFunding,
)

from sim_helpers import config

BTC = 'a:perp:BTC'


def funded(funding: dict[str, Any], **accounts: dict[str, Any]) -> SimConfig:
  """Account `a` (and `accounts`) with a still BTC market at 60000 funded by `funding`."""
  return config(accounts={'a': {}, **accounts}, market={'funding': funding})


def market(funding: Any) -> MarketConfig:
  """A BTC market config with `funding`."""
  return MarketConfig.model_validate({'asset': 'BTC', 'funding': funding})


def test_funding_config_picks_the_model_by_its_keys():
  """`rate` alone is constant, `schedule` a schedule, `mean` a process; `kind` may say so outright."""
  assert market({'rate': '0.0001'}).funding == ConstantFunding(rate=Decimal('0.0001'))
  scheduled = market({'schedule': [[0, '0.0001']], 'interval': 8})
  assert isinstance(scheduled.funding, ScheduledFunding)
  assert scheduled.funding.interval == 8
  assert isinstance(market({'mean': '0.0001'}).funding, ProcessFunding)
  assert isinstance(market({'kind': 'process', 'mean': '0'}).funding, ProcessFunding)
  default = MarketConfig(asset='BTC').funding
  assert default == ConstantFunding(rate=Decimal(0), interval=3600.0)
  again = MarketConfig.model_validate(scheduled.model_dump())
  assert again.funding == scheduled.funding


@pytest.mark.parametrize(
  'funding',
  [
    {'rate': '0.0001', 'interval': 0},
    {'rate': '0.0001', 'typo': 1},
    {'interval': 60},
    {'schedule': []},
    {'mean': '0', 'volatility': '-0.1'},
    {'kind': 'constant', 'mean': '0'},
    {'kind': 'other', 'rate': '0'},
  ],
)
def test_funding_config_refuses_invalid_tables(funding: dict[str, Any]):
  """Zero intervals, unknown keys, missing rates, empty schedules, negative volatility and unknown kinds are errors."""
  with pytest.raises(pydantic.ValidationError):
    market(funding)


@pytest.mark.asyncio
async def test_a_long_pays_a_positive_rate_at_each_interval():
  """Settlement `k` falls `k * interval` after start and moves `-size * mid * rate` into cash."""
  sim = SimMarkets(funded({'rate': '0.0001', 'interval': 10}))
  sim.set_position(BTC, Decimal(2))
  sim.step(elapsed=9.9, dt=0.1)
  assert sim.funding[BTC].payments == []
  assert sim.engine.accounts['a'].cash == Decimal(100_000)
  sim.step(elapsed=10, dt=0.1)
  [payment] = sim.funding[BTC].payments
  assert payment.amount == Decimal(-12)
  assert payment.time == sim.epoch + timedelta(seconds=10)
  assert sim.engine.accounts['a'].cash == Decimal(99_988)
  assert sim.engine.collateral('a').equity == Decimal(99_988)
  sim.step(elapsed=35, dt=25)
  funding = sim.funding[BTC]
  assert [p.amount for p in funding.payments] == [Decimal(-12)] * 3
  assert [r.time - sim.epoch for r in funding.rates] == [
    timedelta(seconds=s) for s in (10, 20, 30)
  ]
  assert sim.engine.accounts['a'].cash == Decimal(99_964)


@pytest.mark.parametrize(
  ('size', 'rate', 'amount'),
  [
    ('2', '0.0001', '-12'),
    ('-2', '0.0001', '12'),
    ('2', '-0.0001', '12'),
    ('-2', '-0.0001', '-12'),
  ],
)
@pytest.mark.asyncio
async def test_sign_of_the_cash_flow(size: str, rate: str, amount: str):
  """Longs pay and shorts receive a positive rate; a negative rate reverses both."""
  sim = SimMarkets(funded({'rate': rate, 'interval': 10}))
  sim.set_position(BTC, Decimal(size))
  sim.step(elapsed=10, dt=0.1)
  assert [p.amount for p in sim.funding[BTC].payments] == [Decimal(amount)]
  assert sim.engine.accounts['a'].cash == Decimal(100_000) + Decimal(amount)


@pytest.mark.asyncio
async def test_flat_positions_and_zero_rates_book_no_payment():
  """A settlement is always a rate row, but a payment only when money moves."""
  sim = SimMarkets(funded({'rate': '0.0001', 'interval': 10}, b={}))
  sim.set_position('b:perp:BTC', Decimal(1))
  sim.set_funding('b:perp:BTC', Decimal(0))
  sim.step(elapsed=10, dt=0.1)
  assert sim.funding[BTC].payments == sim.funding['b:perp:BTC'].payments == []
  assert len(sim.funding[BTC].rates) == len(sim.funding['b:perp:BTC'].rates) == 1


@pytest.mark.asyncio
async def test_next_funding_reads_the_configured_rate_and_clock():
  """`next_funding` answers the current rate, the next settlement time and the interval; `perp_stats` agrees."""
  async with SimMarkets(funded({'rate': '0.0003', 'interval': 600})) as sim:
    sim.set_position(BTC, Decimal(-1))
    first = await sim.next_funding(BTC)
    assert first.rate == Decimal('0.0003')
    assert first.interval == timedelta(seconds=600)
    assert first.time == sim.epoch + timedelta(seconds=600)
    sim.step(elapsed=600, dt=0.1)
    second = await (await sim.perp_market(BTC)).next_funding()
    assert second.time == sim.epoch + timedelta(seconds=1200)
    stats = (await (await sim.perp_exchange('a:perp')).perp_stats())['BTC']
    assert (stats.funding, stats.next_funding_time, stats.funding_interval) == (
      Decimal('0.0003'),
      second.time,
      timedelta(seconds=600),
    )
    rates = await sim.funding_rates(BTC).sync()
    assert [(r.rate, r.time) for r in rates] == [(Decimal('0.0003'), first.time)]
    payments = await sim.funding_payments(BTC, sim.epoch, second.time).sync()
    assert [p.amount for p in payments] == [Decimal(18)]
    before = await sim.funding_payments(
      BTC, sim.epoch, first.time - timedelta(seconds=1)
    )
    assert before == []


@pytest.mark.asyncio
async def test_a_schedule_changes_the_rate_reads_and_settlements_see():
  """The rate in force at a settlement is the one it pays; reads before it show the rate of the moment."""
  sim = SimMarkets(
    funded({'rate': '0.0001', 'schedule': [[15, '-0.0002']], 'interval': 10})
  )
  sim.set_position(BTC, Decimal(1))
  assert sim.funding[BTC].next().rate == Decimal('0.0001')
  sim.step(elapsed=10, dt=10)
  sim.step(elapsed=15, dt=5)
  assert sim.funding[BTC].next().rate == Decimal('-0.0002')
  sim.step(elapsed=20, dt=5)
  assert [p.amount for p in sim.funding[BTC].payments] == [Decimal(-6), Decimal(12)]
  sim.set_funding(BTC, Decimal('0.0005'))
  assert sim.funding[BTC].next().rate == Decimal('0.0005')
  with pytest.raises(ValueError):
    sim.set_funding('a:perp:ETH', Decimal(0))


@pytest.mark.asyncio
async def test_a_process_reverts_and_pausing_freezes_it_but_not_the_settlements():
  """A noiseless process closes `reversion * dt` of its distance to the mean per step; while paused the rate stays, settlements still fall due."""
  sim = SimMarkets(
    funded({'mean': '0', 'rate': '0.001', 'reversion': 0.5, 'interval': 10})
  )
  sim.set_position(BTC, Decimal(1))
  sim.step(elapsed=1, dt=1)
  assert sim.funding[BTC].next().rate == Decimal('0.0005')
  sim.pause(True)
  sim.step(elapsed=10, dt=9)
  assert sim.funding[BTC].next().rate == Decimal('0.0005')
  assert [p.amount for p in sim.funding[BTC].payments] == [Decimal(-30)]


def test_a_schedule_entry_at_start_applies_before_the_first_tick():
  """`schedule = [[0, r]]` is the rate from start on, so a read before any step answers `r`."""
  sim = SimMarkets(funded({'schedule': [[0, '0.0002']], 'interval': 10}))
  assert sim.funding[BTC].next().rate == Decimal('0.0002')


def test_a_slow_tick_settles_each_interval_at_the_rate_of_its_time():
  """A step that catches up on two settlements pays the first at the rate before a scheduled change between them."""
  sim = SimMarkets(
    funded({'rate': '0.0001', 'schedule': [[15, '-0.0002']], 'interval': 10})
  )
  sim.set_position(BTC, Decimal(1))
  sim.step(elapsed=20, dt=20)
  assert [r.rate for r in sim.funding[BTC].rates] == [
    Decimal('0.0001'),
    Decimal('-0.0002'),
  ]
  assert [p.amount for p in sim.funding[BTC].payments] == [Decimal(-6), Decimal(12)]
