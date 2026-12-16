"""The crowd's book of one simulated market, and the merged book with resting orders."""

from typing_extensions import Iterable, Literal
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
import random

from tribulnation.sdk.market import Book

from .config import MarketConfig

Side = Literal[1, -1]
"""`1` buys (bids), `-1` sells (asks)."""


def floor_to(value: Decimal, step: Decimal, /) -> Decimal:
  """`value` rounded down to a multiple of `step`."""
  return (value / step).to_integral_value(ROUND_FLOOR) * step


def ceil_to(value: Decimal, step: Decimal, /) -> Decimal:
  """`value` rounded up to a multiple of `step`."""
  return (value / step).to_integral_value(ROUND_CEILING) * step


@dataclass
class Level:
  """One crowd price level; IOCs consume its size until the next regeneration."""

  price: Decimal
  qty: Decimal
  """Remaining size, in asset units."""


@dataclass
class CrowdBook:
  """Liquidity of everybody else on a market, regenerated around its mid every tick."""

  config: MarketConfig
  bids: list[Level] = field(default_factory=list[Level])
  """Best (highest) first."""
  asks: list[Level] = field(default_factory=list[Level])
  """Best (lowest) first."""
  mid: Decimal | None = None
  """The market mid the levels were generated around."""

  def regenerate(self, mid: Decimal, rng: random.Random):
    """Replace every level with fresh ones around `mid`."""
    config, tick = self.config, self.config.tick_size
    best_bid = floor_to(mid * (1 - config.half_spread), tick)
    best_ask = max(ceil_to(mid * (1 + config.half_spread), tick), best_bid + tick)
    self.mid = mid
    self.bids = self.levels(best_bid, side=1, rng=rng)
    self.asks = self.levels(best_ask, side=-1, rng=rng)

  def levels(self, best: Decimal, *, side: Side, rng: random.Random) -> list[Level]:
    """`config.levels` levels from `best` away from the mid, at least a tick apart."""
    config, tick = self.config, self.config.tick_size
    levels: list[Level] = []
    for i in range(config.levels):
      raw = best * (1 - side * i * config.level_step)
      price = floor_to(raw, tick) if side == 1 else ceil_to(raw, tick)
      if levels:
        last = levels[-1].price
        price = min(price, last - tick) if side == 1 else max(price, last + tick)
      if price > 0:
        qty = floor_to(
          config.level_qty * Decimal(rng.uniform(0.5, 1.5)), config.step_size
        )
        levels.append(Level(price=price, qty=max(qty, config.step_size)))
    return levels

  def side(self, side: Side, /) -> list[Level]:
    """The levels of `side`: bids for `1`, asks for `-1`."""
    return self.bids if side == 1 else self.asks

  def best(self, side: Side, /) -> Decimal | None:
    """Best price with size left on `side`."""
    for level in self.side(side):
      if level.qty > 0:
        return level.price


@dataclass(frozen=True)
class Quote:
  """A resting order as the merged book sees it."""

  side: Side
  price: Decimal
  qty: Decimal
  """Unsigned remaining size."""


def merged(
  crowd: CrowdBook,
  orders: Iterable[Quote],
  *,
  time: datetime,
  levels: int | None = None,
) -> Book:
  """The public book: the crowd's levels plus resting orders, aggregated by price."""
  bids: dict[Decimal, Decimal] = {}
  asks: dict[Decimal, Decimal] = {}
  for level in crowd.bids:
    if level.qty > 0:
      bids[level.price] = bids.get(level.price, Decimal(0)) + level.qty
  for level in crowd.asks:
    if level.qty > 0:
      asks[level.price] = asks.get(level.price, Decimal(0)) + level.qty
  for order in orders:
    book = bids if order.side == 1 else asks
    book[order.price] = book.get(order.price, Decimal(0)) + order.qty
  bid_entries = [
    Book.Entry(price, qty) for price, qty in sorted(bids.items(), reverse=True)
  ]
  ask_entries = [Book.Entry(price, qty) for price, qty in sorted(asks.items())]
  if levels is not None:
    bid_entries, ask_entries = bid_entries[:levels], ask_entries[:levels]
  return Book(bids=bid_entries, asks=ask_entries, time=time)
