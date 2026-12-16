"""Funding of the simulated perpetual markets: each market's rate over time, its settlement clock and the cash flows it books."""

from typing_extensions import Protocol, Sequence, TypeVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
import math
import random

from tribulnation.sdk.market import FundingPayment, FundingRate, NextFunding

from .config import FundingConfig
from .ledger import AccountState, SimMarketState

Row = TypeVar('Row', FundingRate, FundingPayment)


class RateSource(Protocol):
  """A market's funding rate per settlement over time."""

  @property
  def rate(self) -> Decimal:
    """The current rate: the one the next settlement pays, if nothing changes until then."""
    ...

  def step(self, *, elapsed: float, dt: float, rng: random.Random):
    """Advance by `dt` seconds, `elapsed` seconds after start."""
    ...

  def set(self, rate: Decimal, /):
    """Jump to `rate` now; later steps continue from it."""
    ...


@dataclass
class Constant:
  """A rate that changes only when set."""

  rate: Decimal

  def step(self, *, elapsed: float, dt: float, rng: random.Random):
    """Nothing moves."""

  def set(self, rate: Decimal, /):
    """Jump to `rate`."""
    self.rate = rate


@dataclass
class Scheduled:
  """A rate that jumps to scheduled values at given seconds after start."""

  rate: Decimal
  schedule: Sequence[tuple[float, Decimal]]
  """`(seconds, rate)` pairs, sorted by time."""
  done: int = 0
  """Schedule entries applied so far."""

  def __post_init__(self):
    """Apply the entries due at start, so reads before the first tick see them."""
    self.apply(elapsed=0)

  def step(self, *, elapsed: float, dt: float, rng: random.Random):
    """Apply the schedule entries due by `elapsed`."""
    self.apply(elapsed=elapsed)

  def apply(self, *, elapsed: float):
    """Apply the schedule entries due by `elapsed` seconds after start."""
    while self.done < len(self.schedule) and self.schedule[self.done][0] <= elapsed:
      self.rate = self.schedule[self.done][1]
      self.done += 1

  def set(self, rate: Decimal, /):
    """Jump to `rate`; the schedule still applies later entries."""
    self.rate = rate


@dataclass
class MeanReverting:
  """An Ornstein-Uhlenbeck rate: pulled toward `mean`, with normal noise."""

  rate: Decimal
  mean: Decimal
  volatility: Decimal
  """Standard deviation per square root of a second."""
  reversion: float
  """Share of the distance to `mean` closed per second."""

  def step(self, *, elapsed: float, dt: float, rng: random.Random):
    """Advance by `dt` seconds."""
    if dt > 0:
      pull = self.reversion * float(self.mean - self.rate) * dt
      noise = (
        rng.gauss(0, float(self.volatility) * math.sqrt(dt)) if self.volatility else 0.0
      )
      self.rate = Decimal(f'{float(self.rate) + pull + noise:.12g}')

  def set(self, rate: Decimal, /):
    """Jump to `rate`; the process reverts from there."""
    self.rate = rate


def rate_source(config: FundingConfig, /) -> RateSource:
  """The rate source a market's `funding` config describes."""
  match config.kind:
    case 'constant':
      return Constant(rate=config.rate)
    case 'schedule':
      schedule = sorted(config.schedule, key=lambda entry: entry[0])
      return Scheduled(rate=config.rate, schedule=schedule)
    case 'process':
      start = config.mean if config.rate is None else config.rate
      return MeanReverting(
        rate=start,
        mean=config.mean,
        volatility=config.volatility,
        reversion=config.reversion,
      )


@dataclass(eq=False)
class Funding:
  """One market's funding: the rate, the settlement clock and what was settled."""

  source: RateSource
  interval: float
  """Seconds between settlements; settlement `k` falls `k * interval` after start."""
  epoch: datetime
  """UTC wall time of the sim's start."""
  settled: int = 0
  """Settlements done so far."""
  rates: list[FundingRate] = field(default_factory=list[FundingRate])
  """Every settled rate, oldest first, as `funding_rates` reports them."""
  payments: list[FundingPayment] = field(default_factory=list[FundingPayment])
  """The account's non-zero funding cash flows, oldest first (received positive)."""

  @property
  def next_at(self) -> float:
    """Seconds after start of the next settlement."""
    return (self.settled + 1) * self.interval

  def next(self) -> NextFunding:
    """The next settlement, as `next_funding` reports it: the current rate, its time and the interval."""
    return NextFunding(
      rate=self.source.rate,
      time=self.epoch + timedelta(seconds=self.next_at),
      interval=timedelta(seconds=self.interval),
    )

  def advance(
    self,
    market: SimMarketState,
    account: AccountState,
    /,
    *,
    elapsed: float,
    dt: float,
    rng: random.Random,
    paused: bool,
  ):
    """Move to `elapsed` seconds after start, `dt` after the last call, booking every settlement due on the way.

    The rate steps up to each settlement time before it pays, so a settlement
    a slow tick catches up on pays the rate in force at its own time, not a
    later one. While `paused` the rate stays where it is;
    settlements still fall due, at the current mid.
    """
    at = elapsed - dt
    while self.next_at <= elapsed:
      if not paused:
        self.source.step(elapsed=self.next_at, dt=max(self.next_at - at, 0), rng=rng)
      at = max(at, self.next_at)
      self.settle(market, account)
    if not paused:
      self.source.step(elapsed=elapsed, dt=max(elapsed - at, 0), rng=rng)

  def settle(self, market: SimMarketState, account: AccountState, /):
    """Book the next settlement: the position pays `size * mid * rate` in the account's quote asset (longs pay a positive rate)."""
    rate = self.source.rate
    self.settled += 1
    at = self.epoch + timedelta(seconds=self.settled * self.interval)
    self.rates.append(FundingRate(rate=rate, time=at))
    if (amount := -market.ledger.size * market.mid * rate) != 0:
      account.cash += amount
      self.payments.append(FundingPayment(amount=amount, time=at))


def between(
  rows: Sequence[Row], /, *, start: datetime | None, end: datetime | None
) -> list[Row]:
  """The rows timed within `[start, end]`; a `None` bound is open."""
  return [
    row
    for row in rows
    if (start is None or row.time >= start) and (end is None or row.time <= end)
  ]
