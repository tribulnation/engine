"""`SimPanel`: the sim panel's behaviour: venue truth, beliefs, live invariants and recorded controls."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import asyncio
import logging
import time

from typing_extensions import Any, Mapping, Self, get_args

from tribulnation.engine.runtime import Key, Runtime

from .beliefs import Beliefs
from .config import ChecksConfig
from .events import ControlKind, Controlled, Killed
from .faults import METHODS, Fault, FaultKind
from .feed import (
  EVENT_TYPES,
  ChecksData,
  EventData,
  EventType,
  SimSnapshot,
  event_data,
  event_market,
)
from .harness import kill
from .invariants import Invariants
from .prices import Scripted
from .simulator import SimMarkets
from .wire import (
  AccountData,
  AssetData,
  CrowdData,
  FaultData,
  MarketData,
  SimInfo,
  SimStateData,
  account_data,
  book_config_data,
  fault_data,
  market_data,
)

SNAPSHOT_EVENTS = 500
"""Events a snapshot carries"""
BATCH_EVENTS = 500
"""Events a websocket batch carries at most"""
BOOK_LEVELS = 5
"""Levels per side of a market's book in the state"""
log = logging.getLogger(__name__)


class NotRunning(Exception):
  """A kill named a task that isn't running."""


class SimPanel:
  """Reads, controls and live invariants of a running `SimMarkets`, for the `/api/sim` routes.

  Reads go to the venue's state directly: they never apply a fault or lag.
  Every control is recorded in the venue's event log with its actor. Entering
  starts the invariants' position recorder and evaluates them every
  `[sim.checks] interval`.
  """

  def __init__(
    self, sim: SimMarkets, runtime: Runtime, /, *, checks: ChecksConfig, source: str
  ):
    self.sim = sim
    self.runtime = runtime
    self.source = source
    """The config path, for display."""
    self.wall = datetime.now(timezone.utc) - timedelta(
      seconds=time.monotonic() - sim.started
    )
    """Wall clock of the sim's start."""
    self.labels: dict[int, str] = {}
    """Labels of the faults added from the panel, by fault id."""
    self.beliefs = Beliefs(sim, runtime, track_within=checks.track_within)
    self.invariants = Invariants(sim, self.beliefs, checks)
    self.loop: asyncio.Task[None] | None = None

  async def __aenter__(self) -> Self:
    await self.invariants.__aenter__()
    self.invariants.evaluate()
    self.loop = asyncio.create_task(self.evaluating(), name='sim:panel')
    return self

  async def __aexit__(self, *_: object):
    if self.loop is not None:
      self.loop.cancel()
      await asyncio.gather(self.loop, return_exceptions=True)
    await self.invariants.__aexit__()

  async def evaluating(self):
    """Evaluate the invariants every `interval`; a failing evaluation is logged, not fatal."""
    while True:
      await asyncio.sleep(self.invariants.config.interval)
      try:
        self.invariants.evaluate()
      except Exception:
        log.exception('sim panel: evaluation failed')

  # Reads

  def info(self) -> SimInfo:
    """What doesn't change while the sim runs."""
    config = self.sim.config
    return SimInfo(
      source=self.source,
      seed=config.seed,
      tick=config.tick,
      started_at=self.wall,
      fault_kinds=list(get_args(FaultKind)),
      methods=list(METHODS),
    )

  def asset(self, id: str, /) -> AssetData:
    """An asset's price process now.

    Raises:
      KeyError: No such asset.
    """
    if (source := self.sim.prices.get(id)) is not None:
      markets = self.sim.engine.markets.values()
      return AssetData(
        id=id,
        mid=source.mid,
        volatility=source.volatility,
        script_left=source.left if isinstance(source, Scripted) else 0,
        markets=[m.id for m in markets if m.config.asset == id],
      )
    else:
      raise KeyError(f'unknown asset {id!r}')

  def market(self, id: str, /) -> MarketData:
    """A market's settings, book, position and orders now.

    Raises:
      KeyError: No such market.
    """
    if (market := self.sim.engine.markets.get(id)) is not None:
      return market_data(market, book=self.sim.engine.book(id, levels=BOOK_LEVELS))
    else:
      raise KeyError(f'unknown market {id!r}')

  def accounts(self) -> list[AccountData]:
    """Every account and its pool now."""
    engine = self.sim.engine
    return [
      account_data(account, pool=engine.collateral(id))
      for id, account in engine.accounts.items()
    ]

  def faults(self) -> list[FaultData]:
    """Every fault rule, live or spent."""
    now, started = time.monotonic(), self.sim.started
    return [
      fault_data(rule, label=self.labels.get(id), started=started, now=now)
      for id, rule in self.sim.faults.rules.items()
    ]

  def state(self) -> SimStateData:
    """The venue's truth and the beliefs now; evaluates the beliefs."""
    now = time.monotonic()
    return SimStateData(
      at=now - self.sim.started,
      crowd=CrowdData(paused=self.sim.paused),
      assets=[self.asset(id) for id in self.sim.prices],
      markets=[self.market(id) for id in self.sim.engine.markets],
      accounts=self.accounts(),
      faults=self.faults(),
      beliefs=self.beliefs.evaluate(now),
    )

  def checks(self) -> ChecksData:
    """The invariants' latest evaluation."""
    latest = self.invariants.latest
    return latest if latest is not None else self.invariants.evaluate()

  def event(self, seq: int, /) -> EventData:
    """The event at `seq` on the wire."""
    event = self.sim.events[seq]
    return event_data(seq, event, started=self.sim.started, wall=self.wall)

  def events(
    self,
    *,
    after: int | None = None,
    before: int | None = None,
    limit: int = 500,
    market: str | None = None,
    types: list[EventType] | None = None,
  ) -> list[EventData]:
    """Events with `after < seq < before`, of `market` and `types`, oldest first.

    With `after` alone, the first `limit` of them (paging forward); otherwise
    the last `limit` (paging back with `before`). A control matches the market
    it targets.
    """
    log, kinds = self.sim.events, None if not types else set(types)
    low = 0 if after is None else max(after + 1, 0)
    high = len(log) if before is None else min(max(before, 0), len(log))
    picked = [
      seq
      for seq in range(low, high)
      if (market is None or event_market(log[seq]) == market)
      and (kinds is None or EVENT_TYPES[type(log[seq])] in kinds)
    ]
    forward = before is None and after is not None
    return [self.event(seq) for seq in (picked[:limit] if forward else picked[-limit:])]

  def batch(self, after: int, /) -> tuple[list[EventData], int]:
    """Events after `after`, at most `BATCH_EVENTS`, and how many older pending ones were skipped."""
    count = len(self.sim.events)
    first = max(after + 1, count - BATCH_EVENTS)
    return [self.event(seq) for seq in range(first, count)], first - (after + 1)

  def snapshot(self) -> SimSnapshot:
    """Everything the panel shows, with the last `SNAPSHOT_EVENTS` events."""
    count = len(self.sim.events)
    return SimSnapshot(
      t='sim_snapshot',
      info=self.info(),
      state=self.state(),
      checks=self.checks(),
      events=[self.event(seq) for seq in range(max(count - SNAPSHOT_EVENTS, 0), count)],
      last_seq=count - 1,
    )

  # Controls

  def record(self, action: ControlKind, target: str | None, detail: str, *, actor: str):
    """Log a control in the venue's event log."""
    self.sim.engine.record(
      Controlled(
        time=time.monotonic(), action=action, target=target, detail=detail, actor=actor
      )
    )

  async def reset(
    self, config: ChecksConfig | None = None, /, *, actor: str
  ) -> ChecksData:
    """Start the checks over from now, with `config` (default: the current one).

    Raises:
      ValueError: `config` names unknown markets; nothing changed.
    """
    await self.invariants.reset(config)
    self.record('checks_reset', None, 'checks start over from now', actor=actor)
    return self.invariants.evaluate()

  def set_mid(self, asset: str, mid: Decimal, /, *, actor: str) -> AssetData:
    """Jump an asset's mid; its books regenerate at once, filling the resting orders they reach.

    Raises:
      KeyError: No such asset.
    """
    old = self.asset(asset)['mid']
    self.sim.set_mid(asset, mid)
    detail = f'{asset} {old} → {mid} ({change(old, mid)})'
    self.record('set_mid', asset, detail, actor=actor)
    return self.asset(asset)

  def move_mid(self, asset: str, move: Decimal, /, *, actor: str) -> AssetData:
    """Move an asset's mid by `move` (relative), rounded to 12 significant digits like the walk.

    Raises:
      KeyError: No such asset.
    """
    old = self.asset(asset)['mid']
    mid = Decimal(f'{float(old * (1 + move)):.12g}')
    self.sim.set_mid(asset, mid)
    detail = f'{asset} {old} → {mid} ({change(old, mid)})'
    self.record('move_mid', asset, detail, actor=actor)
    return self.asset(asset)

  def set_volatility(
    self, asset: str, volatility: Decimal, /, *, actor: str
  ) -> AssetData:
    """Walk an asset's mid with `volatility` from now on.

    Raises:
      KeyError: No such asset.
    """
    old = self.asset(asset)['volatility']
    self.sim.set_volatility(asset, volatility)
    detail = f'{asset} volatility {old} → {volatility}'
    self.record('volatility', asset, detail, actor=actor)
    return self.asset(asset)

  def set_book(
    self, market: str, changes: Mapping[str, Any], /, *, actor: str
  ) -> MarketData:
    """Change a market's crowd settings and regenerate the books.

    Raises:
      KeyError: No such market.
      ValueError: An invalid change; nothing changed.
    """
    if (state := self.sim.engine.markets.get(market)) is not None:
      before: Mapping[str, object] = book_config_data(state.config, basis=state.basis)
      self.sim.set_book(market, changes)
      detail = ', '.join(f'{k} {before.get(k)} → {v}' for k, v in changes.items())
      self.record('book', market, detail or 'regenerated', actor=actor)
      return self.market(market)
    else:
      raise KeyError(f'unknown market {market!r}')

  def pause(self, paused: bool, /, *, actor: str) -> CrowdData:
    """Freeze or unfreeze the crowd: prices, regenerations and crowd fills."""
    self.sim.pause(paused)
    if paused:
      self.record('pause', None, 'crowd paused', actor=actor)
    else:
      self.record('resume', None, 'crowd resumed', actor=actor)
    return CrowdData(paused=paused)

  def regenerate(self, *, actor: str):
    """Regenerate every crowd around the current mids, filling the resting orders it reaches."""
    self.sim.regenerate()
    self.record('regenerate', None, 'books regenerated', actor=actor)

  def add_fault(
    self, fault: Fault, /, *, label: str | None = None, actor: str
  ) -> FaultData:
    """Activate `fault`, with the label the UI toggles it by.

    Raises:
      ValueError: An unknown account, market or method, or a market of another account.
    """
    if (problem := self.fault_problem(fault)) is not None:
      raise ValueError(problem)
    id = self.sim.faults.add(fault)
    if label is not None:
      self.labels[id] = label
    scope = fault.market or fault.account or 'every account'
    method = '' if fault.method is None else f' {fault.method}'
    named = '' if label is None else f' ({label})'
    detail = f'#{id} {fault.kind} on {scope}{method}{named}'
    self.record('fault_add', str(id), detail, actor=actor)
    rule, now = self.sim.faults.rules[id], time.monotonic()
    return fault_data(rule, label=label, started=self.sim.started, now=now)

  def fault_problem(self, fault: Fault, /) -> str | None:
    """Why the venue can't take `fault`, if it can't."""
    engine = self.sim.engine
    market = None if fault.market is None else engine.markets.get(fault.market)
    if fault.account is not None and fault.account not in engine.accounts:
      return f'unknown account {fault.account!r}'
    elif fault.market is not None and market is None:
      return f'unknown market {fault.market!r}'
    elif market is not None and fault.account not in (None, market.account):
      return f'market {fault.market} is not of account {fault.account}'
    elif fault.method is not None and fault.method not in METHODS:
      return f'unknown method {fault.method!r}'

  def remove_fault(self, id: int, /, *, actor: str):
    """Deactivate a fault; unknown ids are ignored."""
    if (rule := self.sim.faults.rules.get(id)) is not None:
      self.sim.faults.remove(id)
      label = self.labels.pop(id, None)
      named = '' if label is None else f' ({label})'
      detail = f'#{id} {rule.fault.kind}{named}'
      self.record('fault_remove', str(id), detail, actor=actor)

  def clear_faults(self, *, actor: str):
    """Deactivate every fault."""
    count = len(self.sim.faults.rules)
    self.sim.faults.clear()
    self.labels.clear()
    self.record('faults_clear', None, f'{count} faults cleared', actor=actor)

  async def kill(self, process: str, id: str, /, *, restart: bool, actor: str):
    """End a running task's attempt without its `shutdown()`, see `harness.kill`.

    Raises:
      KeyError: No such process.
      NotRunning: The task isn't running.
    """
    if process not in self.runtime.processes:
      raise KeyError(f'no process named {process!r}')
    task = self.runtime.tasks.get(Key(process, id))
    if task is not None and task.status == 'running':
      at = time.monotonic()
      key = f'{process}/{id}'
      self.sim.engine.record(Killed(time=at, task=key, restart=restart, actor=actor))
      await kill(self.runtime, process, id, restart=restart, actor=actor)
    else:
      status = 'not started' if task is None else task.status
      raise NotRunning(f'{process}/{id} is {status}')


def change(old: Decimal, new: Decimal, /) -> str:
  """The relative change from `old` to `new`, e.g. `+1%`."""
  percent = ((new / old - 1) * 100).quantize(Decimal('0.0001')).normalize()
  return f'{percent:+f}%'
