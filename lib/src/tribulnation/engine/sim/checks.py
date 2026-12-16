"""Venue-level invariant checks of a simulation run.

Each check returns human-readable violations (empty = pass), so a test asserts
`== []` and pytest prints them. Positions are sampled by a `Recorder`; fills,
self-trades, rule violations and orders come from the event log.
"""

from typing_extensions import Collection, Mapping, Protocol, Sequence
from dataclasses import dataclass
from decimal import Decimal
import asyncio
import time

from tribulnation.sdk.market import OrderState

from .events import Cancelled, Event, Fill, Placed, RuleViolation, SelfTrade


class Venue(Protocol):
  """What the checks read of a simulated venue (`SimMarkets`)."""

  @property
  def events(self) -> list[Event]: ...

  @property
  def market_ids(self) -> list[str]: ...

  def exposure(self, market: str, /) -> Decimal: ...

  def resting(self, market: str, /) -> list[OrderState]: ...


@dataclass(frozen=True)
class Sample:
  """Every market's position and open order count at one time."""

  time: float
  """`time.monotonic()`."""
  positions: Mapping[str, Decimal]
  orders: Mapping[str, int]


class Recorder:
  """Samples every market's position and open orders every `interval` seconds while running."""

  def __init__(self, sim: Venue, /, *, interval: float = 0.05):
    self.sim = sim
    self.interval = interval
    self.samples: list[Sample] = []
    self.task: asyncio.Task[None] | None = None

  @property
  def started(self) -> float:
    """Time of the first sample."""
    return self.samples[0].time

  def sample(self):
    """Take one sample now."""
    sim = self.sim
    self.samples.append(
      Sample(
        time=time.monotonic(),
        positions={m: sim.exposure(m) for m in sim.market_ids},
        orders={m: len(sim.resting(m)) for m in sim.market_ids},
      )
    )

  def start(self):
    """Sample now and every `interval` until stopped."""
    self.sample()
    self.task = asyncio.create_task(self.sampling(), name='sim:recorder')

  async def sampling(self):
    """The sampling loop."""
    while True:
      await asyncio.sleep(self.interval)
      self.sample()

  async def stop(self):
    """Stop sampling, after a last sample."""
    if self.task is not None:
      self.task.cancel()
      await asyncio.gather(self.task, return_exceptions=True)
      self.task = None
    self.sample()

  async def __aenter__(self) -> 'Recorder':
    self.start()
    return self

  async def __aexit__(self, *_: object):
    await self.stop()

  def at(self, t: float, /) -> str:
    """`t` as seconds since the recorder started, for messages."""
    return f't+{t - self.started:.2f}s'


@dataclass(frozen=True, kw_only=True)
class Group:
  """Markets whose positions net out, e.g. a quoted market and its hedges."""

  markets: Mapping[str, Decimal]
  """Multiplier per market id: the net is the sum of position x multiplier."""
  target: Decimal = Decimal(0)
  tolerance: Decimal = Decimal(0)
  """How far the net may be from `target` without being off."""

  def net(self, positions: Mapping[str, Decimal], /) -> Decimal:
    """The group's net over `positions`."""
    return sum((positions[m] * k for m, k in self.markets.items()), Decimal(0))

  def side(self, positions: Mapping[str, Decimal], /) -> int:
    """`1` or `-1` when the net is off above or below the target, `0` within tolerance."""
    off = self.net(positions) - self.target
    return 0 if abs(off) <= self.tolerance else (1 if off > 0 else -1)


def exposure_settles(
  rec: Recorder, groups: Mapping[str, Group], *, within: float
) -> list[str]:
  """Every excursion of a group's net beyond its tolerance ends within `within` seconds.

  An excursion still open at the last sample counts once it lasted longer than
  `within`.
  """
  violations: list[str] = []
  for name, group in groups.items():
    start: float | None = None
    for sample in rec.samples:
      off = group.side(sample.positions) != 0
      if off and start is None:
        start = sample.time
      elif not off and start is not None:
        if sample.time - start > within:
          violations.append(
            f'{name}: net off target for {sample.time - start:.2f}s from {rec.at(start)}'
            f' (allowed {within}s)'
          )
        start = None
    if start is not None and (last := rec.samples[-1]).time - start > within:
      net = group.net(last.positions)
      violations.append(
        f'{name}: net {net} still off target {group.target} at the end, since {rec.at(start)}'
      )
  return violations


def no_overshoot(rec: Recorder, groups: Mapping[str, Group]) -> list[str]:
  """No taker fill pushes a group's net past the target to the other side after an excursion.

  Once an excursion to one side ended, the next excursion to the other side must
  start with, or follow, a maker fill (a quote filled: new exposure). One started by
  taker fills alone is a hedge too many (Maker plus Rebalancer, a retried route).

  A maker fill during the excursion that moves the net back against it is new
  exposure too, filled while a hedge was in flight. Netted over the excursion
  (maker fills either way; taker fills that move away from the target, a re-hedge
  of that counter, use it up), it lets the next excursion start that far past the
  target, plus the tolerance, because the hedge for the original excursion lands on
  top of it. Taker fills that grow such an excursion beyond that allowance, plus any
  maker fills in its direction, are flagged too (a second hedge landing after the
  first).

  Fills from the recorder's start count, in order. Every maker fill counts as new
  exposure, so a hedge that fills as maker reads as a counter. A taker process
  reversing its direction right after a hedge also matches, so leave its market out
  of the group.
  """
  violations: list[str] = []
  fills = [e for e in rec.sim.events if isinstance(e, Fill) and e.time >= rec.started]
  for name, group in groups.items():
    positions = dict(rec.samples[0].positions)
    last = 0  # side of the latest excursion
    excursion = False  # whether it is still going on
    maker_since = True  # a maker fill happened since it ended
    countered = Decimal(0)  # net new exposure against the excursion, while it lasts
    allowance = Decimal(0)  # how far past the target the next excursion may start
    budget: Decimal | None = (
      None  # how far an excursion started on the allowance may go
    )
    for fill in (f for f in fills if f.market in group.markets):
      before = group.net(positions)
      positions[fill.market] = fill.position
      net = group.net(positions)
      moved = net - before
      if excursion:
        against = -moved * last
        if fill.maker or against < 0:
          countered = max(Decimal(0), countered + against)
      side = group.side(positions)
      off = abs(net - group.target)
      if excursion and side != last:
        excursion, maker_since, allowance = False, False, countered
      if fill.maker and not excursion:
        maker_since = True
      if side != 0 and not excursion:
        budget = None
        if side == -last and not maker_since:
          if off > allowance + group.tolerance:
            violations.append(
              f'{name}: taker fill {fill.trade_id} on {fill.market} at {rec.at(fill.time)}'
              f' took the net to {net}, past {group.target} after an excursion the other way'
            )
          else:
            budget = allowance
        last, excursion, countered = side, True, Decimal(0)
      elif excursion and budget is not None and moved * last > 0:
        if fill.maker:
          budget += moved * last
        elif off > budget + group.tolerance:
          violations.append(
            f'{name}: taker fill {fill.trade_id} on {fill.market} at {rec.at(fill.time)}'
            f' took the net to {net}, further past {group.target} than the maker fills'
            ' that countered the hedge'
          )
          budget = None
  return violations


def within_limits(
  sim: Venue, limits: Mapping[str, tuple[Decimal, Decimal]]
) -> list[str]:
  """Every fill that grows a position, or flips its sign, leaves it within `[-max_short, max_long]`.

  Args:
    limits: `(max_long, max_short)` per market id, in asset units. Fills that
      shrink a position without crossing zero are always allowed: a market
      that started outside its limits may only move toward them.
  """
  violations: list[str] = []
  for fill in sim.events:
    if isinstance(fill, Fill) and (limit := limits.get(fill.market)) is not None:
      max_long, max_short = limit
      before = fill.position - fill.side * fill.qty
      grows = abs(fill.position) > abs(before) or before * fill.position < 0
      if grows and not -max_short <= fill.position <= max_long:
        violations.append(
          f'{fill.market}: fill {fill.trade_id} ({fill.side * fill.qty} at {fill.price},'
          f' order {fill.order_id}) took the position to {fill.position},'
          f' outside [-{max_short}, {max_long}]'
        )
  return violations


def no_self_trades(sim: Venue) -> list[str]:
  """No taker order matched a resting order of its own account."""
  return [
    f'{e.market}: order {e.taker_order} traded {e.qty} at {e.price} against own order {e.maker_order}'
    for e in sim.events
    if isinstance(e, SelfTrade)
  ]


def no_rule_violations(sim: Venue) -> list[str]:
  """No order broke a market's rules (tick, step, minimum size or value)."""
  return [
    f'{e.market}: order {e.client_id or "(no client id)"}: {e.rule}'
    for e in sim.events
    if isinstance(e, RuleViolation)
  ]


def no_resting_orders(
  sim: Venue, accounts: Collection[str] | None = None, *, after: float | None = None
) -> list[str]:
  """No order of `accounts` (default: all) rests at `after` or later (default: now).

  Args:
    after: `time.monotonic()`, e.g. when every task had stopped.
  """
  violations: list[str] = []
  if after is None:
    for market in sim.market_ids:
      if accounts is None or market.split(':', 1)[0] in accounts:
        violations += [
          f'{market}: order {o.id} ({o.qty} at {o.price}) still rests'
          for o in sim.resting(market)
        ]
  else:
    for order, at in resting_at(sim.events, after, accounts):
      violations.append(
        f'{order.market}: order {order.order_id} ({order.side * order.qty} at {order.price},'
        f' placed {at:.2f}s before) rests at or after the cut-off'
      )
  return violations


def resting_at(
  events: Sequence[Event], after: float, accounts: Collection[str] | None
) -> list[tuple[Placed, float]]:
  """Resting orders of `accounts` active at `after`, or placed later, with how long before `after` each was placed."""
  remaining: dict[str, Decimal] = {}
  placed: dict[str, Placed] = {}
  late: list[Placed] = []
  for event in events:
    if (
      isinstance(event, Placed)
      and not event.ioc
      and (accounts is None or event.account in accounts)
    ):
      if event.time >= after:
        late.append(event)
      else:
        placed[event.order_id] = event
        remaining[event.order_id] = event.qty
    elif event.time < after and isinstance(event, Fill) and event.order_id in remaining:
      remaining[event.order_id] -= event.qty
    elif event.time < after and isinstance(event, Cancelled):
      remaining.pop(event.order_id, None)
  active = [placed[id] for id, qty in remaining.items() if qty > 0]
  return [(o, after - o.time) for o in active] + [(o, after - o.time) for o in late]
