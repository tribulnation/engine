"""Fault injection of the simulated venue: fault rules, their registry, and how they change calls and stream messages."""

from typing_extensions import Any, Callable, Iterator, Literal, TypeVar
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from decimal import Decimal
import asyncio
import logging
import random
import time

import pydantic

from tribulnation.sdk import NetworkError, RateLimited

T = TypeVar('T')
log = logging.getLogger(__name__)

FaultKind = Literal[
  'latency',
  'ambiguous',
  'reject',
  'rate_limit',
  'partial',
  'stall',
  'drop',
  'trades_lag',
  'read_lag',
  'outage',
]
StreamName = Literal['depth', 'trades']
METHODS: tuple[str, ...] = (
  'depth',
  'rules',
  'fees',
  'index',
  'delta',
  'position',
  'perp_position',
  'collateral',
  'perp_collateral',
  'leverage',
  'hold',
  'next_funding',
  'open_orders',
  'query_order',
  'place_order',
  'place_orders',
  'cancel_order',
  'cancel_orders',
  'replace_order',
  'replace_orders',
  'cancel_open_orders',
  'depth_stream',
  'trades_stream',
)
"""Every `Fault.method` the venue passes: its calls, then its two streams."""
CallKind = Literal['read', 'write', 'order']
"""What a call does: reads (`read_lag` applies), changes orders, or places them
(`reject` and `partial` apply)."""


@pydantic.with_config(pydantic.ConfigDict(extra='forbid'))
@dataclass(frozen=True, kw_only=True)
class Fault:
  """A fault rule: what goes wrong, where, how often and for how long."""

  kind: FaultKind
  account: str | None = None
  """`None`: every account."""
  market: str | None = None
  """Market id; `None`: every market of the scope, and account-wide calls."""
  method: str | None = None
  """SDK method (`place_orders`, `replace_orders`, `open_orders`, `delta`, ...); for
  stream messages `depth_stream` or `trades_stream`; `None`: all."""
  stream: StreamName | None = None
  """For `stall` and `drop`; `None`: both streams."""
  probability: float = 1.0
  """Per call, or per stream message."""
  count: int | None = None
  """At most this many applications."""
  start: float = 0.0
  """Seconds after the fault is added."""
  duration: float | None = None
  """Seconds active from `start`; `None`: until removed."""
  seconds: float = 0.0
  """`latency`, `stall`, `trades_lag` and `read_lag` amount."""
  jitter: float = 0.0
  """`latency`: uniform +- seconds."""
  phase: Literal['request', 'response'] = 'request'
  """`latency`: hold the call back before it applies, or apply it at once and hold
  the answer back."""
  applied: Literal['yes', 'no', 'random', 'cancel'] = 'random'
  """`ambiguous`: whether the call took effect; `cancel` applies only the cancel step
  of a replace (other calls: not applied)."""
  applied_after: float = 0.0
  """`ambiguous` with `applied='yes'`: seconds after the error until the call lands."""
  fraction: Decimal = Decimal('0.5')
  """`partial`: share of what an immediate order would fill."""


FAULT = pydantic.TypeAdapter(Fault)
"""Validates `[[sim.faults]]` entries."""


def never() -> bool:
  """No placement is rejected."""
  return False


@dataclass(frozen=True, kw_only=True)
class Effects:
  """How the faults picked for a call change what it does."""

  reject: Callable[[], bool] = never
  """Asked once per placement (a batch's each, a replace's after its cancel): whether
  a `reject` fault refuses it."""
  fraction: Decimal | None = None
  """Immediate orders fill only this share (`partial`)."""
  cancel_only: bool = False
  """A replace applies its cancel step only (ambiguous `cancel`)."""
  lag: float = 0.0
  """A read answers as of this many seconds ago (`read_lag`)."""


@dataclass(eq=False)
class Rule:
  """A fault in the registry, with when it was added and how often it applied."""

  id: int
  fault: Fault
  added: float
  """`time.monotonic()` when added."""
  applied: int = 0

  def live(self, now: float, /) -> bool:
    """Whether the fault is active at `now` and has applications left."""
    fault, age = self.fault, now - self.added
    started = age >= fault.start
    running = fault.duration is None or age < fault.start + fault.duration
    left = fault.count is None or self.applied < fault.count
    return started and running and left

  def covers(
    self, *, account: str, market: str | None, method: str, stream: StreamName | None
  ) -> bool:
    """Whether the fault's scope includes this call or stream message."""
    fault = self.fault
    return (
      (fault.account is None or fault.account == account)
      and (fault.market is None or fault.market == market)
      and (fault.method is None or fault.method == method)
      and (fault.stream is None or fault.stream == stream)
    )


Applied = Callable[[Fault, str, 'str | None', str], None]
"""Told of every application: the fault, account, market and method."""


@dataclass(eq=False)
class Faults:
  """The active faults, and the injection points the venue calls."""

  rng: random.Random
  on_applied: Applied | None = None
  rules: dict[int, Rule] = field(default_factory=dict[int, Rule])
  landings: 'set[asyncio.Task[None]]' = field(default_factory=set['asyncio.Task[None]'])
  """Calls that raised and land later."""
  ids: int = 0

  def add(self, fault: Fault, /) -> int:
    """Activate `fault`; returns its id."""
    self.ids += 1
    self.rules[self.ids] = Rule(id=self.ids, fault=fault, added=time.monotonic())
    return self.ids

  def load(self, faults: list[dict[str, Any]], /):
    """Activate faults from `[[sim.faults]]` entries."""
    for entry in faults:
      self.add(FAULT.validate_python(entry))

  def remove(self, id: int, /):
    """Deactivate a fault; unknown ids are ignored."""
    self.rules.pop(id, None)

  def clear(self):
    """Deactivate every fault."""
    self.rules.clear()

  @contextmanager
  def active(self, *faults: Fault) -> Iterator[list[int]]:
    """Activate `faults` for the duration of a `with` block."""
    ids = [self.add(fault) for fault in faults]
    try:
      yield ids
    finally:
      for id in ids:
        self.remove(id)

  def applications(self, id: int, /) -> int:
    """How many times a fault applied so far."""
    return self.rules[id].applied if id in self.rules else 0

  def pick(
    self,
    kind: FaultKind,
    *,
    account: str,
    market: str | None,
    method: str,
    stream: StreamName | None = None,
  ) -> Fault | None:
    """The first live fault of `kind` covering the call that fires (by its probability); counts the application."""
    now = time.monotonic()
    for rule in list(self.rules.values()):
      fault = rule.fault
      if (
        fault.kind == kind
        and rule.live(now)
        and rule.covers(account=account, market=market, method=method, stream=stream)
        and self.rng.random() < fault.probability
      ):
        rule.applied += 1
        log.info('sim fault %s on %s %s %s', kind, account, market or '-', method)
        if self.on_applied is not None:
          self.on_applied(fault, account, market, method)
        return fault

  async def call(
    self,
    apply: Callable[[Effects], T],
    *,
    account: str,
    market: str | None,
    method: str,
    kind: CallKind,
    latency: float = 0.0,
    jitter: float = 0.0,
  ) -> T:
    """Run a venue call through the faults: `outage`, `rate_limit`, `latency`, then `ambiguous`; `reject` per placement.

    `apply` changes the venue (or reads it) synchronously; it runs at most once,
    maybe late. Half of the account's `latency` passes before it applies, half
    before the answer.

    Raises:
      NetworkError: An outage, or an ambiguous outcome (applied or not).
      RateLimited: A rate limit; nothing applied.
      OrderRejected: Raised by `apply` for a rejected placement (`Effects.reject`):
        a single placement, or a replace after its cancel step; a batch returns it
        per entry.
    """
    scope: dict[str, Any] = {'account': account, 'market': market, 'method': method}
    if self.pick('outage', **scope) is not None:
      raise NetworkError(f'sim: {account} is unreachable')
    elif self.pick('rate_limit', **scope) is not None:
      raise RateLimited(f'sim: {method} rate limited')
    before = after = self.delay(latency, jitter) / 2
    if (slow := self.pick('latency', **scope)) is not None:
      if slow.phase == 'request':
        before += self.delay(slow.seconds, slow.jitter)
      else:
        after += self.delay(slow.seconds, slow.jitter)
    partial = self.pick('partial', **scope) if kind == 'order' else None
    lagged = self.pick('read_lag', **scope) if kind == 'read' else None
    effects = Effects(
      reject=lambda: kind == 'order' and self.pick('reject', **scope) is not None,
      fraction=None if partial is None else partial.fraction,
      lag=0.0 if lagged is None else lagged.seconds,
    )
    if before > 0:
      await asyncio.sleep(before)
    if (ambiguous := self.pick('ambiguous', **scope)) is not None:
      outcome = ambiguous.applied
      if outcome == 'random':
        outcome = 'yes' if self.rng.random() < 0.5 else 'no'
      if outcome == 'yes' and ambiguous.applied_after > 0:
        self.land(apply, effects, after=ambiguous.applied_after, method=method)
      elif outcome == 'yes':
        settle(apply, effects, method=method)
      elif outcome == 'cancel':
        settle(apply, replace(effects, cancel_only=True), method=method)
      if after > 0:
        await asyncio.sleep(after)
      raise NetworkError(f'sim: {method} timed out')
    result = apply(effects)
    if after > 0:
      await asyncio.sleep(after)
    return result

  def delay(self, seconds: float, jitter: float, /) -> float:
    """`seconds` +- uniform `jitter`, never negative."""
    return max(seconds + (self.rng.uniform(-jitter, jitter) if jitter else 0.0), 0.0)

  def land(
    self,
    apply: Callable[[Effects], Any],
    effects: Effects,
    *,
    after: float,
    method: str,
  ):
    """Apply a call that already raised, `after` seconds from now."""

    async def landing():
      await asyncio.sleep(after)
      settle(apply, effects, method=method)

    task = asyncio.create_task(landing(), name=f'sim:{method}:landing')
    self.landings.add(task)
    task.add_done_callback(self.landings.discard)

  async def close(self):
    """Cancel late landings still pending."""
    for task in list(self.landings):
      task.cancel()
    await asyncio.gather(*self.landings, return_exceptions=True)


def settle(apply: Callable[[Effects], Any], effects: Effects, *, method: str):
  """Apply a call whose caller already got an error; what it raises only goes to the log."""
  try:
    apply(effects)
  except Exception as exc:
    log.info('sim: %s applied behind an error failed: %r', method, exc)
