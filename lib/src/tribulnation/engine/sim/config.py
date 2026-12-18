"""The `[sim]` table of an engine config: the simulated venue's assets, accounts, markets and faults."""

from typing_extensions import Annotated, Any, Collection, Literal, cast
from decimal import Decimal
from pathlib import Path
import tomllib

import pydantic

SimVenueId = Literal[
  'hyperliquid_testnet',
  'aster_testnet',
  'dydx_testnet',
  'extended_testnet',
  'lighter_testnet',
]
"""Venue ids a sim account may report: testnets only, valid on the gateway wire.
`aster_testnet` makes `TradableMarket` send IOCs as `LIMIT` with an IOC setting."""


class Model(pydantic.BaseModel):
  """Base of the `[sim]` models: unknown keys are errors, so typos don't pass silently.
  Attribute docstrings are field descriptions in the JSON schema (`tn engine schema`)."""

  model_config = pydantic.ConfigDict(extra='forbid', use_attribute_docstrings=True)


class AssetConfig(Model):
  """One asset's price process, shared by every market trading it (`[sim.assets.<asset>]`)."""

  price: Decimal
  """Starting mid."""
  volatility: Decimal = Decimal('0.0005')
  """Relative standard deviation of the mid per square root of a second."""
  script: list[tuple[float, Decimal]] = []
  """Mids to jump to at given seconds after start, `[[seconds, price], ...]`; the walk
  continues from each."""


FUNDING_INTERVAL = 3600.0
"""Seconds between funding settlements unless a market sets `interval`: hourly, as on
Hyperliquid, dYdX, Extended and Lighter."""


class ConstantFunding(Model):
  """A funding rate that stays put (`funding = {rate = 0.0001}`)."""

  kind: Literal['constant'] = 'constant'
  rate: Decimal
  """Rate per settlement, relative (0.0001 = 1bp of the position's notional)."""
  interval: float = pydantic.Field(default=FUNDING_INTERVAL, gt=0)
  """Seconds between settlements, the first one `interval` after start."""


class ScheduledFunding(Model):
  """A funding rate that changes at given seconds after start (`funding = {schedule = [[0, 0.0001], [60, -0.0002]]}`)."""

  kind: Literal['schedule'] = 'schedule'
  rate: Decimal = Decimal(0)
  """Rate per settlement before the first scheduled change."""
  schedule: list[tuple[float, Decimal]] = pydantic.Field(min_length=1)
  """`[[seconds, rate], ...]`: the rate from that many seconds after start on."""
  interval: float = pydantic.Field(default=FUNDING_INTERVAL, gt=0)
  """Seconds between settlements, the first one `interval` after start."""


class ProcessFunding(Model):
  """A mean-reverting (Ornstein-Uhlenbeck) funding rate, stepped every tick (`funding = {mean = 0.0001, volatility = 0.00001}`).

  Each tick of `dt` seconds moves the rate by `reversion * (mean - rate) * dt`
  plus a normal draw with standard deviation `volatility * sqrt(dt)`.
  """

  kind: Literal['process'] = 'process'
  mean: Decimal
  """Long-run rate per settlement."""
  rate: Decimal | None = None
  """Starting rate per settlement; `None`: `mean`."""
  volatility: Decimal = pydantic.Field(default=Decimal(0), ge=0)
  """Standard deviation of the rate per square root of a second."""
  reversion: float = pydantic.Field(default=0.001, ge=0)
  """Share of the distance to `mean` closed per second."""
  interval: float = pydantic.Field(default=FUNDING_INTERVAL, gt=0)
  """Seconds between settlements, the first one `interval` after start."""


def funding_kind(data: Any, /) -> str:
  """Which funding model a raw `funding` table describes: `kind` if given, else
  `schedule` with a `schedule` key, `process` with a `mean` key, `constant` otherwise."""
  if isinstance(data, dict):
    keys = cast(dict[str, Any], data)
    if 'kind' in keys:
      return str(keys['kind'])
    elif 'schedule' in keys:
      return 'schedule'
    elif 'mean' in keys:
      return 'process'
    else:
      return 'constant'
  else:
    return str(getattr(data, 'kind', 'constant'))


FundingConfig = Annotated[
  Annotated[ConstantFunding, pydantic.Tag('constant')]
  | Annotated[ScheduledFunding, pydantic.Tag('schedule')]
  | Annotated[ProcessFunding, pydantic.Tag('process')],
  pydantic.Discriminator(funding_kind),
]
"""A perp market's funding rate (`[sim.accounts.<account>.markets.<symbol>.funding]`):
constant, scheduled or a mean-reverting process. Longs pay `position * mark * rate`
(in the account's quote asset) to shorts at every settlement when the rate is positive."""


class MarketConfig(Model):
  """One perpetual market of an account (`[sim.accounts.<account>.markets.<symbol>]`)."""

  asset: str
  """Asset of `[sim.assets]` whose price the market follows."""
  tick_size: Decimal = Decimal('0.1')
  step_size: Decimal = Decimal('0.001')
  min_qty: Decimal = Decimal('0.001')
  min_value: Decimal | None = None
  """Minimum notional of an order, in quote units."""
  maker_fee: Decimal = Decimal('0.0002')
  taker_fee: Decimal = Decimal('0.0005')
  half_spread: Decimal = Decimal('0.0001')
  """Relative distance of the crowd's best bid and ask from the market mid."""
  level_step: Decimal = Decimal('0.0001')
  """Relative distance between crowd levels."""
  level_qty: Decimal = Decimal('0.5')
  """Crowd size per level, in asset units, randomized by +-50%."""
  levels: int = pydantic.Field(default=20, ge=1)
  """Crowd levels per side."""
  basis: Decimal = Decimal(0)
  """Relative offset of this market's mid from the asset's."""
  basis_noise: Decimal = Decimal('0.00005')
  """Relative standard deviation of an independent per-market wobble, drawn every tick."""
  touch_fill: Decimal = pydantic.Field(default=Decimal('0.3'), ge=0, le=1)
  """Share of a resting order filled per tick while the crowd's opposite best equals its price."""
  position: Decimal = Decimal(0)
  """Starting position, in asset units."""
  funding: FundingConfig = ConstantFunding(rate=Decimal(0))
  """Funding rate and settlement interval; default: zero, hourly."""


BOOK_FIELDS = (
  'half_spread',
  'level_step',
  'level_qty',
  'levels',
  'basis',
  'basis_noise',
  'touch_fill',
)
"""`MarketConfig` fields of the crowd that may change while the sim runs"""


class AccountConfig(Model):
  """One account with one cross-margin perpetual pool (`[sim.accounts.<account>]`)."""

  balance: Decimal = Decimal(100_000)
  """Starting cash of the pool, in quote units."""
  quote: str = 'USDC'
  """Quote asset of every market of the account: fees, collateral and rules."""
  venue_id: SimVenueId = 'hyperliquid_testnet'
  leverage: Decimal = pydantic.Field(default=Decimal(10), gt=0)
  latency: float = pydantic.Field(default=0.0, ge=0)
  """Seconds per call, half before it applies and half before it answers."""
  jitter: float = pydantic.Field(default=0.0, ge=0)
  """Uniform +- seconds added to `latency`."""
  reports_fill: bool = True
  """Placement responses carry `filled_qty`; false (as on dYdX and Lighter) leaves it
  None, so callers read an IOC's outcome back with `query_order`. `place_order(confirm=)`
  answers an immediate order's fill at once when true, and reads it back when false."""
  trade_ids: Literal['both', 'order', 'client', 'none'] = 'both'
  """Which order ids a fill on the trades stream names: both, the venue's order id
  only, the client order id only, or neither."""
  markets: dict[str, MarketConfig] = {}
  """Markets by symbol: `sim_a.markets.BTC` is market `sim_a:perp:BTC`."""


class GroupConfig(Model):
  """Markets whose positions net out, for the panel's exposure checks (`[sim.checks.groups.<name>]`)."""

  markets: dict[str, Decimal]
  """Multiplier per market id: the net is the sum of position times multiplier."""
  target: Decimal = Decimal(0)
  tolerance: Decimal = pydantic.Field(default=Decimal(0), ge=0)
  """How far the net may be from `target` without being off."""


class ChecksConfig(Model):
  """The invariants the sim panel evaluates live (`[sim.checks]`)."""

  groups: dict[str, GroupConfig] = {}
  """Netting groups; empty: one per asset over all its markets, multiplier 1,
  target 0, tolerance the largest step size."""
  limits: dict[str, tuple[Decimal, Decimal]] = {}
  """`(max_long, max_short)` per market id, asset units; empty: `within_limits` is off."""
  settle_within: float = pydantic.Field(default=5.0, gt=0)
  """Seconds a group's net may stay off target (`exposure_settles`)."""
  track_within: float = pydantic.Field(default=3.0, gt=0)
  """Seconds a belief may disagree with the venue before `beliefs_track` fails."""
  interval: float = pydantic.Field(default=1.0, gt=0)
  """Seconds between evaluations."""

  def unknown_markets(self, markets: Collection[str], /) -> list[str]:
    """Market ids of `groups` and `limits` that aren't in `markets`."""
    named = [*self.limits, *(m for g in self.groups.values() for m in g.markets)]
    return sorted({m for m in named if m not in markets})


class SimConfig(Model):
  """The simulated venue (`[sim]`)."""

  seed: int | None = None
  """Seed of the price walks and crowd books; latency and scheduling still vary."""
  tick: float = pydantic.Field(default=0.1, gt=0)
  """Seconds between price steps, crowd regenerations and book publications."""
  assets: dict[str, AssetConfig] = {}
  accounts: dict[str, AccountConfig] = {}
  faults: list[dict[str, Any]] = []
  """Faults active from start (`[[sim.faults]]`), validated as `sim.faults.Fault`."""
  checks: ChecksConfig = ChecksConfig()
  """The sim panel's live invariants."""

  @pydantic.model_validator(mode='after')
  def known_assets(self) -> 'SimConfig':
    """Every market follows a configured asset."""
    for account, settings in self.accounts.items():
      for symbol, market in settings.markets.items():
        if market.asset not in self.assets:
          raise ValueError(
            f'market {account}:perp:{symbol} follows unknown asset {market.asset!r}'
          )
    if unknown := self.checks.unknown_markets(self.market_ids):
      raise ValueError(f'[sim.checks] names unknown markets: {", ".join(unknown)}')
    return self

  @property
  def market_ids(self) -> list[str]:
    """Every configured market id, `<account>:perp:<symbol>`."""
    return [
      f'{account}:perp:{symbol}'
      for account, settings in self.accounts.items()
      for symbol in settings.markets
    ]


def load_sim(path: Path | str) -> SimConfig:
  """The `[sim]` table of the TOML file at `path`.

  Raises:
    ValueError: The file has no `[sim]` table.
  """
  with open(path, 'rb') as f:
    data = tomllib.load(f)
  return sim_config(data, source=str(path))


def sim_config(data: dict[str, Any], *, source: str = 'config') -> SimConfig:
  """The `[sim]` table of a loaded engine config.

  Raises:
    ValueError: There is no `[sim]` table.
  """
  if (table := data.get('sim')) is not None:
    return SimConfig.model_validate(table)
  else:
    raise ValueError(f'{source} has no [sim] table')
