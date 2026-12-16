"""JSON wire shapes of the sim panel's venue state (truth, faults, beliefs) and requests, and their converters."""

from datetime import datetime
from decimal import Decimal

import pydantic
from typing_extensions import Literal, TypedDict

from tribulnation.sdk.market import Book, PerpCollateral

from .book import Side
from .config import MarketConfig, Model
from .events import OrderType
from .faults import FAULT, Fault, FaultKind, Rule, StreamName
from .ledger import AccountState, RestingOrder, SimMarketState

# Reads


class SimInfo(TypedDict):
  """What doesn't change while the sim runs."""

  source: str
  """Config path."""
  seed: int | None
  tick: float
  """Seconds between price steps."""
  started_at: datetime
  """Wall clock of the sim's start, when `at` is 0."""
  fault_kinds: list[FaultKind]
  methods: list[str]
  """Every `Fault.method` the venue passes, stream ones included."""


class AssetData(TypedDict):
  """One asset's price process."""

  id: str
  mid: Decimal
  volatility: Decimal
  script_left: int
  """Scripted jumps not applied yet (0 for a plain walk)."""
  markets: list[str]


class BookConfigData(TypedDict):
  """The editable crowd settings of a market."""

  half_spread: Decimal
  level_step: Decimal
  level_qty: Decimal
  levels: int
  basis: Decimal
  """The market's current basis."""
  basis_noise: Decimal
  touch_fill: Decimal


class LevelData(TypedDict):
  """One price level of a book."""

  price: Decimal
  qty: Decimal


class OrderData(TypedDict):
  """A resting order as the venue has it."""

  id: str
  client_id: str | None
  side: Side
  price: Decimal
  qty: Decimal
  """Unsigned, original."""
  remaining: Decimal
  """Unsigned."""
  order_type: OrderType


class MarketData(TypedDict):
  """One market as the venue has it now."""

  id: str
  """`<account>:perp:<symbol>`."""
  account: str
  symbol: str
  asset: str
  tick_size: Decimal
  step_size: Decimal
  book: BookConfigData
  mid: Decimal
  bids: list[LevelData]
  """Merged public book (crowd and resting orders), best first, top 5."""
  asks: list[LevelData]
  position: Decimal
  """Signed, market units (sim multipliers are 1)."""
  entry: Decimal
  orders: list[OrderData]
  """In placement order."""


class AccountData(TypedDict):
  """One account and its cross-margin pool."""

  id: str
  venue_id: str
  quote: str
  latency: float
  equity: Decimal
  free: Decimal
  margin: Decimal
  """Initial margin."""
  markets: list[str]


class CrowdData(TypedDict):
  """Whether the crowd is frozen."""

  paused: bool


class FaultSpec(TypedDict):
  """`sim.faults.Fault` as JSON, every field."""

  kind: FaultKind
  account: str | None
  market: str | None
  method: str | None
  stream: StreamName | None
  probability: float
  count: int | None
  start: float
  duration: float | None
  seconds: float
  jitter: float
  phase: Literal['request', 'response']
  applied: Literal['yes', 'no', 'random', 'cancel']
  applied_after: float
  fraction: Decimal


class FaultData(TypedDict):
  """A fault rule in the registry."""

  id: int
  fault: FaultSpec
  label: str | None
  """Given when added from the panel (the UI's toggle presets); None for config faults."""
  added_at: float
  applied: int
  live: bool
  """Started, within its duration, with applications left."""


class BeliefOrder(TypedDict):
  """An order a task believes rests on its market."""

  id: str | None
  """Venue order id; None while unknown."""
  client_id: str | None
  owner: str | None
  side: Side
  price: Decimal
  qty: Decimal
  status: str
  """`live`, `uncertain` or `reserved` for an OrderManager."""


class BeliefData(TypedDict):
  """What a task whose id is a market believes of it, next to the venue."""

  market: str
  task: str
  """`process/id`."""
  ready: bool | None
  """Its `ready` State; None when it declares none."""
  position: Decimal | None
  """Its `position` State; None when unknown or not declared."""
  orders: list[BeliefOrder] | None
  """Its `orders` State; None when not declared."""
  position_agrees: bool | None
  """None: skipped (not ready, position unknown or not declared)."""
  orders_agree: bool | None
  """Venue and believed id sets are equal, ignoring orders without an id; None: skipped."""
  missing: list[str]
  """Venue order ids the task doesn't list (strays to it)."""
  unknown: list[str]
  """Ids the task lists that the venue doesn't have."""
  disagreeing_for: float | None
  """Seconds since it started disagreeing; None while it agrees or is skipped."""


class SimStateData(TypedDict):
  """The venue's truth and the beliefs, now."""

  at: float
  crowd: CrowdData
  assets: list[AssetData]
  markets: list[MarketData]
  accounts: list[AccountData]
  faults: list[FaultData]
  beliefs: list[BeliefData]


# Requests


class SetMid(Model):
  """Jump an asset's mid to `mid`."""

  mid: Decimal = pydantic.Field(gt=0)


class MoveMid(Model):
  """Move an asset's mid by `move`, relative: 0.01 is +1 %."""

  move: Decimal = pydantic.Field(gt=-1)


MidReq = SetMid | MoveMid


class VolatilityReq(Model):
  """Walk an asset's mid with `volatility` from now on."""

  volatility: Decimal = pydantic.Field(ge=0)


class BookReq(Model):
  """A market's crowd settings to change; only the given ones change."""

  half_spread: Decimal | None = pydantic.Field(default=None, ge=0)
  level_step: Decimal | None = pydantic.Field(default=None, ge=0)
  level_qty: Decimal | None = pydantic.Field(default=None, gt=0)
  levels: int | None = pydantic.Field(default=None, ge=1)
  basis: Decimal | None = pydantic.Field(default=None, gt=-1)
  basis_noise: Decimal | None = pydantic.Field(default=None, ge=0)
  touch_fill: Decimal | None = pydantic.Field(default=None, ge=0, le=1)


class CrowdReq(Model):
  """Pause or resume the crowd."""

  paused: bool


class AddFaultReq(Model):
  """A fault to add, with the label the UI toggles by."""

  fault: Fault
  label: str | None = None


class KillReq(Model):
  """How to kill a task."""

  restart: bool = True
  """Start it again with the same params, as a supervisor would."""


# Converters


def fault_data(
  rule: Rule, /, *, label: str | None, started: float, now: float
) -> FaultData:
  """A registry rule on the wire."""
  spec: FaultSpec = FAULT.dump_python(rule.fault, mode='json')
  return FaultData(
    id=rule.id,
    fault=spec,
    label=label,
    added_at=rule.added - started,
    applied=rule.applied,
    live=rule.live(now),
  )


def book_config_data(config: MarketConfig, /, *, basis: Decimal) -> BookConfigData:
  """A market's editable crowd settings, with its current `basis`."""
  return BookConfigData(
    half_spread=config.half_spread,
    level_step=config.level_step,
    level_qty=config.level_qty,
    levels=config.levels,
    basis=basis,
    basis_noise=config.basis_noise,
    touch_fill=config.touch_fill,
  )


def order_data(order: RestingOrder, /) -> OrderData:
  """A resting order on the wire."""
  return OrderData(
    id=order.id,
    client_id=order.client_id,
    side=order.side,
    price=order.price,
    qty=order.qty,
    remaining=order.remaining,
    order_type=order.type,
  )


def market_data(market: SimMarketState, /, *, book: Book) -> MarketData:
  """A market's settings, book, position and resting orders on the wire."""
  config = market.config
  account, _, symbol = market.id.split(':', 2)
  return MarketData(
    id=market.id,
    account=account,
    symbol=symbol,
    asset=config.asset,
    tick_size=config.tick_size,
    step_size=config.step_size,
    book=book_config_data(config, basis=market.basis),
    mid=market.mid,
    bids=[LevelData(price=e.price, qty=e.qty) for e in book.bids],
    asks=[LevelData(price=e.price, qty=e.qty) for e in book.asks],
    position=market.ledger.size,
    entry=market.ledger.entry,
    orders=[order_data(o) for o in market.orders.values()],
  )


def account_data(account: AccountState, /, *, pool: PerpCollateral) -> AccountData:
  """An account and its pool on the wire."""
  config = account.config
  return AccountData(
    id=account.id,
    venue_id=config.venue_id,
    quote=config.quote,
    latency=config.latency,
    equity=pool.equity,
    free=pool.free_collateral,
    margin=pool.initial_margin,
    markets=list(account.markets),
  )
