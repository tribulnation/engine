"""JSON wire shapes of the sim panel's event log, checks and websocket messages, and their converters."""

from datetime import datetime, timedelta
from decimal import Decimal
import dataclasses

from typing_extensions import Literal, TypedDict, cast

from .book import Side
from .config import ChecksConfig
from .events import (
  Cancelled,
  ControlKind,
  Controlled,
  Event,
  FaultApplied,
  Fill,
  Killed,
  OrderType,
  Placed,
  Rejected,
  RuleViolation,
  SelfTrade,
)
from .wire import SimInfo, SimStateData

EventType = Literal[
  'placed',
  'cancelled',
  'rejected',
  'fill',
  'self_trade',
  'rule_violation',
  'fault',
  'kill',
  'control',
]
CheckName = Literal[
  'no_self_trades',
  'no_rule_violations',
  'within_limits',
  'exposure_settles',
  'no_overshoot',
  'beliefs_track',
]

# Events: `seq` is the index in the event log, `at` seconds since the sim started.


class PlacedData(TypedDict):
  """`events.Placed`."""

  type: Literal['placed']
  seq: int
  at: float
  ts: datetime
  account: str
  market: str
  order_id: str
  client_id: str | None
  side: Side
  price: Decimal
  qty: Decimal
  order_type: OrderType
  ioc: bool


class CancelledData(TypedDict):
  """`events.Cancelled`."""

  type: Literal['cancelled']
  seq: int
  at: float
  ts: datetime
  account: str
  market: str
  order_id: str
  client_id: str | None
  remaining: Decimal


class RejectedData(TypedDict):
  """`events.Rejected`."""

  type: Literal['rejected']
  seq: int
  at: float
  ts: datetime
  account: str
  market: str
  client_id: str | None
  reason: str


class FillData(TypedDict):
  """`events.Fill`."""

  type: Literal['fill']
  seq: int
  at: float
  ts: datetime
  trade_id: str
  account: str
  market: str
  order_id: str
  client_id: str | None
  side: Side
  qty: Decimal
  price: Decimal
  maker: bool
  fee: Decimal
  counterparty: str | None
  position: Decimal
  """After the fill."""


class SelfTradeData(TypedDict):
  """`events.SelfTrade`."""

  type: Literal['self_trade']
  seq: int
  at: float
  ts: datetime
  account: str
  market: str
  taker_order: str
  maker_order: str
  qty: Decimal
  price: Decimal


class RuleViolationData(TypedDict):
  """`events.RuleViolation`."""

  type: Literal['rule_violation']
  seq: int
  at: float
  ts: datetime
  account: str
  market: str
  client_id: str | None
  rule: str


class FaultAppliedData(TypedDict):
  """`events.FaultApplied`."""

  type: Literal['fault']
  seq: int
  at: float
  ts: datetime
  kind: str
  account: str
  market: str | None
  method: str


class KilledData(TypedDict):
  """`events.Killed`."""

  type: Literal['kill']
  seq: int
  at: float
  ts: datetime
  task: str
  restart: bool
  actor: str


class ControlledData(TypedDict):
  """`events.Controlled`."""

  type: Literal['control']
  seq: int
  at: float
  ts: datetime
  action: ControlKind
  target: str | None
  detail: str
  actor: str


EventData = (
  PlacedData
  | CancelledData
  | RejectedData
  | FillData
  | SelfTradeData
  | RuleViolationData
  | FaultAppliedData
  | KilledData
  | ControlledData
)
# Checks


class CheckData(TypedDict):
  """One invariant's latest evaluation since the last reset."""

  name: CheckName
  label: str
  detail: str
  """What it checks with which config."""
  status: Literal['pass', 'fail', 'off']
  """off: not configured."""
  violations: list[str]
  """Newest last, at most `VIOLATIONS_KEPT`."""
  count: int
  """Every violation, uncapped."""
  first_failed_at: float | None
  """`at` of the first evaluation that failed since the reset."""
  checked_at: float


class GroupData(TypedDict):
  """A netting group."""

  markets: dict[str, Decimal]
  """Multiplier per market."""
  target: Decimal
  tolerance: Decimal


class ChecksConfigData(TypedDict):
  """`[sim.checks]` with the default groups filled in."""

  groups: dict[str, GroupData]
  limits: dict[str, tuple[Decimal, Decimal]]
  """`(max_long, max_short)` per market."""
  settle_within: float
  track_within: float
  interval: float


class ChecksData(TypedDict):
  """Every invariant's latest evaluation."""

  since: float
  """`at` of the last reset (0: the start)."""
  config: ChecksConfigData
  checks: list[CheckData]


# Websocket messages


class SimSnapshot(TypedDict):
  """`GET /api/sim`, and the first websocket message."""

  t: Literal['sim_snapshot']
  info: SimInfo
  state: SimStateData
  checks: ChecksData
  events: list[EventData]
  """The last `SNAPSHOT_EVENTS`."""
  last_seq: int
  """-1 when the log is empty."""


class SimStateEvent(TypedDict):
  """The state, every 0.25 s."""

  t: Literal['sim_state']
  state: SimStateData


class SimEventsEvent(TypedDict):
  """Events since the last message, at most `BATCH_EVENTS`."""

  t: Literal['sim_events']
  events: list[EventData]
  skipped: int
  """Older pending events left out; `GET /api/sim/events` has them."""


class SimChecksEvent(TypedDict):
  """The latest evaluation, every check interval."""

  t: Literal['sim_checks']
  checks: ChecksData


class PingEvent(TypedDict):
  """Keep-alive while idle."""

  t: Literal['ping']


SimFeedEvent = SimSnapshot | SimStateEvent | SimEventsEvent | SimChecksEvent | PingEvent

# Converters


EVENT_TYPES: dict[type[Event], EventType] = {
  Placed: 'placed',
  Cancelled: 'cancelled',
  Rejected: 'rejected',
  Fill: 'fill',
  SelfTrade: 'self_trade',
  RuleViolation: 'rule_violation',
  FaultApplied: 'fault',
  Killed: 'kill',
  Controlled: 'control',
}
"""The wire `type` of each event record."""


def event_data(
  seq: int, event: Event, /, *, started: float, wall: datetime
) -> EventData:
  """`event` on the wire; `started` is the sim's monotonic start, `wall` its wall clock.

  Every field but `time` (and a fill's `executed`, which `ts` replaces) is kept;
  a placement's `type` is its `order_type`.
  """
  fields = {
    f.name: getattr(event, f.name)
    for f in dataclasses.fields(event)
    if f.name not in ('time', 'executed')
  }
  if isinstance(event, Placed):
    fields['order_type'] = fields.pop('type')
  at = event.time - started
  data = {
    'type': EVENT_TYPES[type(event)],
    'seq': seq,
    'at': at,
    'ts': wall + timedelta(seconds=at),
    **fields,
  }
  return cast(EventData, data)


def event_market(event: Event, /) -> str | None:
  """The market `event` concerns: its `market`, or a control's target."""
  if isinstance(event, Controlled):
    return event.target
  elif not isinstance(event, Killed):
    return event.market


def checks_config_data(config: ChecksConfig, /) -> ChecksConfigData:
  """A resolved `[sim.checks]` on the wire."""
  return ChecksConfigData(
    groups={
      name: GroupData(
        markets=dict(group.markets), target=group.target, tolerance=group.tolerance
      )
      for name, group in config.groups.items()
    },
    limits=dict(config.limits),
    settle_within=config.settle_within,
    track_within=config.track_within,
    interval=config.interval,
  )
