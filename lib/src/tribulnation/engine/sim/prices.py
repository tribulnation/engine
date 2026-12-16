"""Price sources of the simulated venue: one mid per asset, stepped every tick."""

from typing_extensions import Protocol, Sequence
from dataclasses import dataclass
from decimal import Decimal
import math
import random

from .config import AssetConfig


class PriceSource(Protocol):
  """An asset's mid over time."""

  @property
  def mid(self) -> Decimal:
    """The current mid."""
    ...

  @property
  def volatility(self) -> Decimal:
    """Relative standard deviation of the mid per square root of a second."""
    ...

  def set_volatility(self, volatility: Decimal, /):
    """Walk with `volatility` from now on."""
    ...

  def step(self, *, elapsed: float, dt: float, rng: random.Random) -> Decimal:
    """Advance by `dt` seconds, `elapsed` seconds after start; returns the new mid."""
    ...

  def set(self, mid: Decimal, /):
    """Jump to `mid` now; later steps continue from it."""
    ...


@dataclass
class RandomWalk:
  """A geometric random walk."""

  mid: Decimal
  volatility: Decimal
  """Relative standard deviation per square root of a second."""

  def step(self, *, elapsed: float, dt: float, rng: random.Random) -> Decimal:
    """Advance by `dt` seconds."""
    if self.volatility > 0 and dt > 0:
      move = math.exp(rng.gauss(0, float(self.volatility) * math.sqrt(dt)))
      self.mid = Decimal(f'{float(self.mid) * move:.12g}')
    return self.mid

  def set(self, mid: Decimal, /):
    """Jump to `mid`."""
    self.mid = mid

  def set_volatility(self, volatility: Decimal, /):
    """Walk with `volatility` from now on."""
    self.volatility = volatility


@dataclass
class Scripted:
  """A random walk that jumps to scripted mids at given seconds after start."""

  walk: RandomWalk
  script: Sequence[tuple[float, Decimal]]
  """`(seconds, mid)` pairs, sorted by time."""
  done: int = 0
  """Script entries applied so far."""

  @property
  def mid(self) -> Decimal:
    """The current mid."""
    return self.walk.mid

  @property
  def volatility(self) -> Decimal:
    """The walk's volatility."""
    return self.walk.volatility

  @property
  def left(self) -> int:
    """Script entries not applied yet."""
    return len(self.script) - self.done

  def step(self, *, elapsed: float, dt: float, rng: random.Random) -> Decimal:
    """Apply the script entries due by `elapsed`, then walk."""
    while self.done < len(self.script) and self.script[self.done][0] <= elapsed:
      self.walk.set(self.script[self.done][1])
      self.done += 1
    return self.walk.step(elapsed=elapsed, dt=dt, rng=rng)

  def set(self, mid: Decimal, /):
    """Jump to `mid`; the script still applies later entries."""
    self.walk.set(mid)

  def set_volatility(self, volatility: Decimal, /):
    """Walk with `volatility` from now on."""
    self.walk.set_volatility(volatility)


def price_source(config: AssetConfig, /) -> PriceSource:
  """The source an asset's config describes."""
  walk = RandomWalk(mid=config.price, volatility=config.volatility)
  if config.script:
    return Scripted(walk=walk, script=sorted(config.script, key=lambda entry: entry[0]))
  else:
    return walk
