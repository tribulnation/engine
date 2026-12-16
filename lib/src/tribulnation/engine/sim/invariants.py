"""The sim panel's live invariants: the venue checks over everything since the last reset, plus `beliefs_track`."""

from decimal import Decimal
import time

from typing_extensions import Self

from tribulnation.sdk.market import OrderState

from .beliefs import Beliefs
from .checks import (
  Group,
  Recorder,
  exposure_settles,
  no_overshoot,
  no_rule_violations,
  no_self_trades,
  within_limits,
)
from .config import ChecksConfig, GroupConfig
from .events import Event
from .feed import CheckData, CheckName, ChecksData, checks_config_data
from .simulator import SimMarkets

VIOLATIONS_KEPT = 50
"""Violations a check reports, newest last"""
SAMPLE_INTERVAL = 0.25
"""Seconds between position samples"""


class Window:
  """The venue as the checks see it since a reset: the event log from `since` on, the rest as is."""

  def __init__(self, sim: SimMarkets, since: int, /):
    self.sim = sim
    self.since = since

  @property
  def events(self) -> list[Event]:
    """Events from the reset on."""
    return self.sim.events[self.since :]

  @property
  def market_ids(self) -> list[str]:
    """Every market id."""
    return self.sim.market_ids

  def exposure(self, market: str, /) -> Decimal:
    """A market's signed position now."""
    return self.sim.exposure(market)

  def resting(self, market: str, /) -> list[OrderState]:
    """A market's active orders now."""
    return self.sim.resting(market)


def resolved(config: ChecksConfig, sim: SimMarkets, /) -> ChecksConfig:
  """`config` with default groups when it has none: one per asset over its markets, multiplier 1, target 0, tolerance the largest step.

  Raises:
    ValueError: It names unknown markets.
  """
  markets = sim.engine.markets
  if unknown := config.unknown_markets(markets):
    raise ValueError(f'[sim.checks] names unknown markets: {", ".join(unknown)}')
  elif config.groups:
    return config
  else:
    groups: dict[str, GroupConfig] = {}
    for asset in sim.prices:
      if of := [m for m in markets.values() if m.config.asset == asset]:
        groups[asset] = GroupConfig(
          markets={m.id: Decimal(1) for m in of},
          tolerance=max(m.config.step_size for m in of),
        )
    return config.model_copy(update={'groups': groups})


class Invariants:
  """Evaluates every check over a window of the venue since the last reset.

  Entering starts the window's position recorder; `evaluate` runs the checks,
  which recompute from the window's history each time.
  """

  def __init__(self, sim: SimMarkets, beliefs: Beliefs, config: ChecksConfig, /):
    self.sim = sim
    self.beliefs = beliefs
    self.config = resolved(config, sim)
    self.raw = config
    """The config as given, before the default groups."""
    beliefs.track_within = self.config.track_within
    self.since_seq = 0
    """Index of the first event in the window."""
    self.since = 0.0
    """Seconds since the sim started, of the last reset."""
    self.recorder = Recorder(Window(sim, 0), interval=SAMPLE_INTERVAL)
    self.failed: dict[CheckName, float] = {}
    """When each check first failed since the reset, in seconds since the sim started."""
    self.latest: ChecksData | None = None

  async def __aenter__(self) -> Self:
    self.recorder.start()
    return self

  async def __aexit__(self, *_: object):
    await self.recorder.stop()

  async def reset(self, config: ChecksConfig | None = None, /):
    """Start over from now, with `config` (default: the current one).

    Raises:
      ValueError: `config` names unknown markets; nothing changed.
    """
    raw = self.raw if config is None else config
    self.config, self.raw = resolved(raw, self.sim), raw
    self.beliefs.track_within = self.config.track_within
    old = self.recorder
    self.since_seq = len(self.sim.events)
    self.since = time.monotonic() - self.sim.started
    self.recorder = Recorder(Window(self.sim, self.since_seq), interval=SAMPLE_INTERVAL)
    self.recorder.start()
    await old.stop()
    self.beliefs.clear()
    self.failed.clear()

  def evaluate(self) -> ChecksData:
    """Run every check over the window; evaluates the beliefs too."""
    now, config = time.monotonic(), self.config
    at, started = now - self.sim.started, self.sim.started
    self.beliefs.evaluate(now)
    window, rec = Window(self.sim, self.since_seq), self.recorder
    groups = {
      name: Group(markets=g.markets, target=g.target, tolerance=g.tolerance)
      for name, g in config.groups.items()
    }
    grouped = '; '.join(
      f'{name}: {len(g.markets)} markets, target {g.target} ± {g.tolerance}'
      for name, g in config.groups.items()
    )
    limits = '; '.join(
      f'{m} [-{short}, {long}]' for m, (long, short) in config.limits.items()
    )
    believers = ', '.join(self.believer_keys())
    rows: list[tuple[CheckName, str, str, list[str] | None]] = [
      (
        'no_self_trades',
        'No self-trades',
        'No taker order matched a resting order of its own account',
        no_self_trades(window),
      ),
      (
        'no_rule_violations',
        'No rule violations',
        "Every order keeps its market's tick, step, minimum size and value",
        no_rule_violations(window),
      ),
      (
        'within_limits',
        'Positions within limits',
        limits or 'No [sim.checks.limits]',
        within_limits(window, config.limits) if config.limits else None,
      ),
      (
        'exposure_settles',
        f'Net exposure settles within {config.settle_within:g} s',
        grouped or 'No groups',
        exposure_settles(rec, groups, within=config.settle_within) if groups else None,
      ),
      (
        'no_overshoot',
        'No hedge overshoot',
        grouped or 'No groups',
        no_overshoot(rec, groups) if groups else None,
      ),
      (
        'beliefs_track',
        f'Beliefs track the venue within {config.track_within:g} s',
        f'Position and order ids of {believers}' if believers else 'No believers',
        self.beliefs.violations(now, started=started),
      ),
    ]
    self.latest = ChecksData(
      since=self.since,
      config=checks_config_data(config),
      checks=[self.check(*row, at=at) for row in rows],
    )
    return self.latest

  def believer_keys(self) -> list[str]:
    """Task keys of the believers."""
    return [f'{a.task.process.name}/{a.task.id}' for _, a in self.beliefs.believers()]

  def check(
    self,
    name: CheckName,
    label: str,
    detail: str,
    violations: list[str] | None,
    /,
    *,
    at: float,
  ) -> CheckData:
    """One check's result; `None` violations: not configured."""
    if violations:
      self.failed.setdefault(name, at)
    return CheckData(
      name=name,
      label=label,
      detail=detail,
      status='off' if violations is None else 'fail' if violations else 'pass',
      violations=(violations or [])[-VIOLATIONS_KEPT:],
      count=len(violations or []),
      first_failed_at=self.failed.get(name),
      checked_at=at,
    )
