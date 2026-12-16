"""Worker → coordinator batches of dashboard values: latest State values and every `ui` Stream event."""

from typing_extensions import Any
from contextvars import Context
from dataclasses import dataclass, field
import asyncio
import logging
import pickle

from tribulnation.engine.manager.wire import safe_repr
from tribulnation.engine.runtime import StateUpdate, StreamUpdate

from .protocol import Connection

logger = logging.getLogger(__name__)


@dataclass(eq=False)
class StateForwarder:
  """Send the coordinator the latest value of each dashboard State, at most every `interval`."""

  link: Connection
  interval: float = 0.1
  pending: dict[tuple[str, str, str], StateUpdate] = field(default_factory=dict)
  flusher: 'asyncio.Task[None] | None' = None

  def updated(self, update: StateUpdate, /):
    """State handler: keep the latest value, and make sure a flush is coming."""
    self.pending[(update.process, update.id, update.name)] = update
    if self.flusher is None:
      self.flusher = asyncio.create_task(
        self.flush(), name='worker:states', context=Context()
      )

  async def flush(self):
    """Send pending values, then wait `interval`; end once nothing is pending."""
    try:
      while self.pending:
        pending, self.pending = self.pending, {}
        rows = [
          (u.process, u.id, u.attempt, u.name, u.value, u.updated_at)
          for u in pending.values()
        ]
        try:
          self.link.send('states', rows)
        except Exception:
          self.link.send('states', [portable_row(row) for row in rows])
        await asyncio.sleep(self.interval)
    finally:
      self.flusher = None


@dataclass(eq=False)
class StreamForwarder:
  """Send the coordinator every event of `ui` Streams, batched every `interval`.

  Unlike States, every event is kept, up to `max_rows` pending; later ones are
  dropped and counted until the next batch goes out.
  """

  link: Connection
  interval: float = 0.1
  max_rows: int = 10_000
  pending: list[tuple[Any, ...]] = field(default_factory=list)
  dropped: int = 0
  """Events dropped since the worker started, for a full batch."""
  flusher: 'asyncio.Task[None] | None' = None

  def published(self, update: StreamUpdate, /):
    """Stream handler: queue the event, and make sure a flush is coming."""
    if len(self.pending) >= self.max_rows:
      self.dropped += 1
      return
    self.pending.append((
      update.process,
      update.id,
      update.attempt,
      update.name,
      update.event,
      update.ts,
    ))
    if self.flusher is None:
      self.flusher = asyncio.create_task(
        self.flush(), name='worker:streams', context=Context()
      )

  async def flush(self):
    """Send pending events, then wait `interval`; end once nothing is pending."""
    reported = self.dropped
    try:
      while self.pending:
        rows, self.pending = self.pending, []
        try:
          self.link.send('streams', rows)
        except (pickle.PicklingError, TypeError, AttributeError):
          self.link.send('streams', [portable_row(row) for row in rows])
        if self.dropped > reported:
          logger.warning(
            'dropped %d stream events: the coordinator fell behind',
            self.dropped - reported,
          )
          reported = self.dropped
        await asyncio.sleep(self.interval)
    finally:
      self.flusher = None


def portable_row(row: tuple[Any, ...], /) -> tuple[Any, ...]:
  """A State or Stream row whose value can be pickled: its `repr` if it can't."""
  try:
    pickle.dumps(row[4], protocol=5)
    return row
  except Exception:
    return (*row[:4], safe_repr(row[4]), row[5])
