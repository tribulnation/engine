"""Event log records of the simulated venue: orders, fills, self-trades, rule violations, faults, the sim panel's controls and kills, and the editor's applies."""

from typing_extensions import Literal
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from .book import Side

OrderType = Literal['MARKET', 'LIMIT', 'POST_ONLY']
ControlKind = Literal[
  'set_mid',
  'move_mid',
  'volatility',
  'book',
  'pause',
  'resume',
  'regenerate',
  'fault_add',
  'fault_remove',
  'faults_clear',
  'checks_reset',
  'apply',
]
"""What a sim panel control changed; `apply` is the editor restarting the run (`sim.session`)."""


@dataclass(frozen=True, kw_only=True)
class Placed:
  """An order was accepted."""

  time: float
  account: str
  market: str
  order_id: str
  client_id: str | None
  side: Side
  price: Decimal
  qty: Decimal
  """Unsigned, asset units."""
  type: OrderType
  ioc: bool


@dataclass(frozen=True, kw_only=True)
class Cancelled:
  """An order left the book unfilled: cancelled, or the unfilled rest of an IOC."""

  time: float
  account: str
  market: str
  order_id: str
  client_id: str | None
  remaining: Decimal


@dataclass(frozen=True, kw_only=True)
class Rejected:
  """An order was refused; nothing rests and nothing filled."""

  time: float
  account: str
  market: str
  client_id: str | None
  reason: str


@dataclass(frozen=True, kw_only=True)
class Fill:
  """One side of an execution, for the account whose order it filled."""

  time: float
  executed: datetime
  """UTC, as `Trade.time` reports it."""
  trade_id: str
  account: str
  market: str
  order_id: str
  client_id: str | None
  side: Side
  qty: Decimal
  """Unsigned, asset units."""
  price: Decimal
  maker: bool
  fee: Decimal
  """In the account's quote asset."""
  counterparty: str | None
  """Account of the other side; `None` for the crowd."""
  position: Decimal
  """The account's position on the market after this fill."""


@dataclass(frozen=True, kw_only=True)
class SelfTrade:
  """A taker matched a resting order of the same account."""

  time: float
  account: str
  market: str
  taker_order: str
  maker_order: str
  qty: Decimal
  price: Decimal


@dataclass(frozen=True, kw_only=True)
class RuleViolation:
  """An order broke the market's rules (tick, step, minimum size or value)."""

  time: float
  account: str
  market: str
  client_id: str | None
  rule: str


@dataclass(frozen=True, kw_only=True)
class FaultApplied:
  """A fault changed a call or a stream message."""

  time: float
  kind: str
  account: str
  market: str | None
  method: str


@dataclass(frozen=True, kw_only=True)
class Killed:
  """A task was killed from the sim panel: its attempt ended without `shutdown()`."""

  time: float
  task: str
  """Task key, `process/id`."""
  restart: bool
  """Whether it was started again with the same params."""
  actor: str


@dataclass(frozen=True, kw_only=True)
class Controlled:
  """An operator changed the venue from the sim panel."""

  time: float
  action: ControlKind
  target: str | None
  """Asset, market or fault id it changed; `None` for the whole venue."""
  detail: str
  """Human-readable, e.g. `BTC 60000 → 60600 (+1%)`."""
  actor: str


Event = (
  Placed
  | Cancelled
  | Rejected
  | Fill
  | SelfTrade
  | RuleViolation
  | FaultApplied
  | Killed
  | Controlled
)
