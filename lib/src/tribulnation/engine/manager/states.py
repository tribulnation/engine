"""Live dashboard States: the latest value of each, published at a throttled rate.

A State can be set thousands of times a second, so a set only records the
latest value here. Values are serialized and published at most once per
`interval` per State, and only while someone listens.
"""

from collections.abc import Callable
from contextvars import Context
from dataclasses import dataclass, field
import asyncio

from tribulnation.engine.runtime import StateUpdate

from .wire import StateEvent, state_event

StateKey = tuple[str, str, str]
"""A State of a task: `(process, id, name)`."""


@dataclass(eq=False)
class StateFeed:
  """Turn State updates into throttled `state` websocket events."""

  publish: Callable[[StateEvent], None]
  """Sends an event to every listener."""
  listening: Callable[[], bool]
  """Whether anyone listens; updates are dropped while nobody does."""
  start: Callable[[str, str], int]
  """A task's current start, by process and id."""
  interval: float = 0.25
  """Seconds between publishes of the same State."""
  pending: dict[StateKey, tuple[StateUpdate, int]] = field(default_factory=dict)
  """Latest unpublished update of each State, with its task's start."""
  flusher: 'asyncio.Task[None] | None' = None

  def updated(self, update: StateUpdate):
    """State handler: keep the latest value, and make sure a flush is coming."""
    if not self.listening():
      return
    key = (update.process, update.id, update.name)
    self.pending[key] = (update, self.start(update.process, update.id))
    if self.flusher is None:
      self.flusher = asyncio.create_task(
        self.flush(), name='manager:state-feed', context=Context()
      )

  async def flush(self):
    """Publish pending values, then wait `interval`; end once nothing is pending.

    Publishing right away when idle keeps single updates prompt, while waiting
    between flushes bounds each State to one event per interval.
    """
    try:
      while self.pending:
        pending, self.pending = self.pending, {}
        for update, start in pending.values():
          self.publish(state_event(update, start=start))
        await asyncio.sleep(self.interval)
    finally:
      self.flusher = None
