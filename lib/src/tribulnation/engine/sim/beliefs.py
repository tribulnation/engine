"""What tasks believe of their market's position and orders, next to the venue's truth, with how long each disagrees."""

from decimal import Decimal, InvalidOperation
from dataclasses import dataclass
import time

from pydantic_core import to_jsonable_python
from typing_extensions import Any, Iterator

from tribulnation.engine.runtime import Attempt, Runtime
from tribulnation.engine.runtime.task import key_str

from .simulator import SimMarkets
from .wire import BeliefData, BeliefOrder


@dataclass
class Episode:
  """A time a task's belief disagreed with the venue."""

  task: str
  start: float
  """`time.monotonic()` of the first evaluation that disagreed."""
  detail: str
  """The latest disagreement."""
  end: float | None = None
  """`time.monotonic()` of the first evaluation that agreed again."""

  def length(self, now: float, /) -> float:
    """Seconds it lasted, or has lasted until `now`."""
    return (now if self.end is None else self.end) - self.start


class Beliefs:
  """The believers of every market and their disagreement episodes.

  A task whose id is a market id and that declares a `position` and/or `orders`
  State believes them of that market. While its `ready` State is false nothing
  is compared. Positions compare exactly (sim multipliers are 1, and an
  OrderManager's `baseline` is taken to be 0); orders compare by venue id,
  ignoring believed orders without one.
  """

  def __init__(self, sim: SimMarkets, runtime: Runtime, /, *, track_within: float):
    self.sim = sim
    self.runtime = runtime
    self.track_within = track_within
    """Seconds an episode may last before it is a violation."""
    self.open: dict[str, Episode] = {}
    """Disagreements going on, by task key."""
    self.closed: list[Episode] = []
    """Ended disagreements that lasted longer than `track_within`."""

  def clear(self):
    """Forget every episode."""
    self.open.clear()
    self.closed.clear()

  def believers(self) -> Iterator[tuple[str, Attempt]]:
    """Market and attempt of every active task whose id is a market id and that declares `position` or `orders`."""
    markets, tasks = self.sim.engine.markets, self.runtime.tasks
    for key in sorted(tasks, key=lambda k: (k.id, k.process)):
      task = tasks[key]
      if (
        task.id in markets
        and task.active
        and (attempt := task.attempt) is not None
        and ('position' in attempt.cells or 'orders' in attempt.cells)
      ):
        yield task.id, attempt

  def evaluate(self, now: float | None = None, /) -> list[BeliefData]:
    """Every believer's view next to the venue; opens, updates and closes episodes."""
    now = time.monotonic() if now is None else now
    beliefs = [
      self.belief(market, attempt, now) for market, attempt in self.believers()
    ]
    seen = {b['task'] for b in beliefs}
    for task in [t for t in self.open if t not in seen]:
      self.track(task, None, now)
    return beliefs

  def belief(self, market: str, attempt: Attempt, now: float, /) -> BeliefData:
    """What `attempt` believes of `market`, compared with the venue unless it isn't ready."""
    cells, venue = attempt.cells, self.sim.engine.markets[market]
    task = key_str(attempt.task.key)
    ready = bool(cells['ready']()) if 'ready' in cells else None
    position = decimal(plain(cells['position']())) if 'position' in cells else None
    orders = believed_orders(plain(cells['orders']())) if 'orders' in cells else None
    skipped = ready is False
    size = venue.ledger.size
    position_agrees = None if skipped or position is None else position == size
    missing: list[str] = []
    unknown: list[str] = []
    orders_agree = None
    if not skipped and orders is not None:
      ids = {o['id'] for o in orders if o['id'] is not None}
      missing, unknown = (
        sorted(set(venue.orders) - ids),
        sorted(ids - set(venue.orders)),
      )
      orders_agree = not missing and not unknown
    problems: list[str] = []
    if position_agrees is False:
      problems.append(f'position {position}, venue {size}')
    if orders_agree is False:
      problems.append(f'orders: {len(missing)} missing, {len(unknown)} unknown')
    return BeliefData(
      market=market,
      task=task,
      ready=ready,
      position=position,
      orders=orders,
      position_agrees=position_agrees,
      orders_agree=orders_agree,
      missing=missing,
      unknown=unknown,
      disagreeing_for=self.track(task, '; '.join(problems) or None, now),
    )

  def track(self, task: str, problem: str | None, now: float, /) -> float | None:
    """Open, update or close `task`'s episode; returns how long it has disagreed."""
    episode = self.open.get(task)
    if problem is not None and episode is not None:
      episode.detail = problem
      return episode.length(now)
    elif problem is not None:
      self.open[task] = Episode(task=task, start=now, detail=problem)
      return 0.0
    elif episode is not None:
      episode.end = now
      del self.open[task]
      if episode.length(now) > self.track_within:
        self.closed.append(episode)

  def violations(self, now: float, /, *, started: float) -> list[str]:
    """Episodes longer than `track_within`, oldest first; `started` is the sim's start, for times."""
    episodes = sorted([*self.closed, *self.open.values()], key=lambda e: e.start)
    return [
      f'{e.task}: {e.detail} for {e.length(now):.1f} s from t+{e.start - started:.2f}s'
      for e in episodes
      if e.length(now) > self.track_within
    ]


def plain(value: object, /) -> Any:
  """A State value as JSON-compatible data."""
  return to_jsonable_python(value, fallback=repr)


def decimal(value: object, /) -> Decimal | None:
  """`value` as a Decimal, if it is a number."""
  if isinstance(value, (str, int, float)) and not isinstance(value, bool):
    try:
      return Decimal(str(value))
    except InvalidOperation:
      pass


def believed_orders(value: object, /) -> list[BeliefOrder] | None:
  """An `orders` State's entries that have a price and a size; None when it isn't a list."""
  if isinstance(value, list):
    entries: list[Any] = value
    orders: list[BeliefOrder] = []
    for entry in entries:
      if (
        isinstance(entry, dict)
        and (price := decimal(entry.get('price'))) is not None
        and (qty := decimal(entry.get('qty'))) is not None
      ):
        fields: dict[str, Any] = entry
        orders.append(
          BeliefOrder(
            id=text(fields.get('id')),
            client_id=text(fields.get('client_id')),
            owner=text(fields.get('owner')),
            side=1 if fields.get('side') in (1, '1') else -1,
            price=price,
            qty=qty,
            status=str(fields.get('status', 'live')),
          )
        )
    return orders


def text(value: object, /) -> str | None:
  """`value` as a string, unless it is None."""
  return None if value is None else str(value)
