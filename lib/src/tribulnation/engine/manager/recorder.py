"""Persist runtime events to the store: task snapshots, attempts and logs.

Runtime handlers must not block, so events are queued here and written by
background workers: task and attempt writes in order, logs in batches. Events
are numbered by start here too, and passed on with it to the recorder's own
handlers (the API's live feed).
"""

from collections.abc import Awaitable, Callable
from contextvars import Context
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
import asyncio
import contextlib
import logging

from typing_extensions import TypeVar

from tribulnation.engine.config import DaemonConfig
from tribulnation.engine.process import Status, TaskInfo
from tribulnation.engine.runtime import LogEntry

from .store import AttemptRecord, LogRecord, Store

log = logging.getLogger(__name__)

Write = Callable[[], Awaitable[object]]

T = TypeVar('T')
S = TypeVar('S')

Key = tuple[str, str]
"""A task's `(process, id)`."""

FINAL: frozenset[Status] = frozenset({'stopped', 'error'})


@dataclass
class OpenAttempt:
  """An attempt seen starting and not yet seen ending."""

  start: int
  number: int
  started_at: datetime
  began: bool
  """Seen past `starting`: a later `starting` with the same number ends it."""


@dataclass(eq=False)
class AttemptTracker:
  """Number a task's starts and derive attempt rows from its status changes.

  Every start, restart or auto-start creates a new task record in the
  runtime, whose first snapshot is `starting` at attempt 0. No other snapshot
  has attempt 0: attempts only grow within a record, and the first attempt
  begins in that same `starting` status, so it emits no change of its own.
  That snapshot opens the key's next start, continuing from `starts`.

  `TaskInfo` carries the current attempt only. An attempt opens once it has a
  start time, and ends when the task finishes, when a new attempt number shows
  up (recovery after dependency loss, or a new start), or when the task goes
  back to `starting` for a policy restart. At that point `error` and
  `traceback` describe the attempt that ended.
  """

  open: dict[Key, OpenAttempt] = field(default_factory=dict)
  starts: dict[Key, int] = field(default_factory=dict)
  """Latest start of each task, seen or stored."""

  def start(self, process: str, id: str) -> int:
    """A task's latest start; `0` if it was never started."""
    return self.starts.get((process, id), 0)

  def update(self, info: TaskInfo) -> list[AttemptRecord]:
    """Attempt rows to write for one status change; numbers a new start."""
    key = (info.process, info.id)
    if info.attempt == 0 and info.status == 'starting':
      self.starts[key] = self.starts.get(key, 0) + 1
    else:
      self.starts.setdefault(key, 1)
    start = self.starts[key]
    records: list[AttemptRecord] = []
    ended: int | None = None
    current = self.open.get(key)
    if current is not None and (
      info.attempt != current.number
      or info.status in FINAL
      or (info.status == 'starting' and current.began)
    ):
      records.append(
        AttemptRecord(
          process=info.process,
          id=info.id,
          start=current.start,
          attempt=current.number,
          started_at=current.started_at,
          ended_at=info.stopped_at or datetime.now(timezone.utc),
          error=info.error,
          traceback=info.traceback,
        )
      )
      del self.open[key]
      ended = current.number
      current = None
    if current is not None:
      current.began = current.began or info.status != 'starting'
    elif (
      info.status not in FINAL
      and info.started_at is not None
      and info.attempt >= 1
      and info.attempt != ended
    ):
      self.open[key] = OpenAttempt(
        start, info.attempt, info.started_at, began=info.status != 'starting'
      )
      records.append(
        AttemptRecord(
          process=info.process,
          id=info.id,
          start=start,
          attempt=info.attempt,
          started_at=info.started_at,
        )
      )
    return records


@dataclass(eq=False)
class Recorder:
  """Queue runtime events and write them to the store in the background."""

  store: Store
  logs: DaemonConfig.LogsConfig = field(default_factory=DaemonConfig.LogsConfig)
  attempts: AttemptTracker = field(default_factory=AttemptTracker)
  change_handlers: list[Callable[[TaskInfo, int], None]] = field(default_factory=list)
  """Called on every status change, with the task's start."""
  log_handlers: list[Callable[[LogEntry, int | None], None]] = field(
    default_factory=list
  )
  """Called with every log entry, with the start of its task."""
  writes: asyncio.Queue[Write] = field(default_factory=asyncio.Queue)
  """Ordered task and attempt writes."""
  log_queue: asyncio.Queue[LogRecord] = field(init=False)
  log_flush: asyncio.Event = field(default_factory=asyncio.Event)
  """Set to write queued logs at once, without waiting out `batch_interval`."""
  unstored_logs: int = 0
  """Log entries queued and not yet stored."""
  dropped_logs: int = 0
  """Log entries dropped because the queue was full."""
  workers: list[asyncio.Task[None]] = field(default_factory=list)

  def __post_init__(self):
    self.log_queue = asyncio.Queue(maxsize=self.logs.queue_size)

  async def load(self):
    """Continue start numbers from the store; call before any event."""
    self.attempts.starts.update(await self.store.last_starts())

  def changed(self, info: TaskInfo):
    """Change handler: store the snapshot and the attempts it opens or ends."""
    records = self.attempts.update(info)
    start = self.attempts.start(info.process, info.id)
    self.writes.put_nowait(partial(self.store.upsert_task, info, start=start))
    for record in records:
      self.writes.put_nowait(partial(self.store.upsert_attempt, record))
    for handler in self.change_handlers:
      notify(handler, info, start)

  def logged(self, entry: LogEntry):
    """Log handler: queue the entry with its start, or count it as dropped."""
    start = self.attempts.starts.get((entry.process, entry.id))
    try:
      self.log_queue.put_nowait(LogRecord(entry=entry, start=start))
      self.unstored_logs += 1
    except asyncio.QueueFull:
      self.dropped_logs += 1
    for handler in self.log_handlers:
      notify(handler, entry, start)

  def start(self):
    """Start the writers and the retention loop, outside any attempt's context."""
    for name, worker in (
      ('store-writer', self.write_tasks),
      ('log-writer', self.write_logs),
      ('log-retention', self.prune_logs),
    ):
      self.workers.append(
        asyncio.create_task(worker(), name=f'manager:{name}', context=Context())
      )

  async def flush(self):
    """Wait until every queued write is stored."""
    await self.flush_logs()
    await self.writes.join()

  async def flush_logs(self):
    """Write the queued logs now, and wait until they are stored."""
    if self.unstored_logs:
      # Only while entries wait: set with none, it would cut the next batch short.
      self.log_flush.set()
      await self.log_queue.join()

  async def stop(self):
    """Drain the queues, then stop the workers."""
    await self.flush()
    for worker in self.workers:
      worker.cancel()
    for worker in self.workers:
      with contextlib.suppress(asyncio.CancelledError):
        await worker
    self.workers.clear()

  async def write_tasks(self):
    """Apply task and attempt writes one at a time, in order."""
    while True:
      write = await self.writes.get()
      try:
        await write()
      except Exception:
        log.exception('failed to store task change')
      finally:
        self.writes.task_done()

  async def write_logs(self):
    """Insert queued logs `batch_interval` after the first, or on a flush, `batch_size` at a time."""
    while True:
      if self.log_queue.empty():
        # Every entry is stored, so no flush is waiting.
        self.log_flush.clear()
      batch = [await self.log_queue.get()]
      with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(self.log_flush.wait(), self.logs.batch_interval)
      self.log_flush.clear()
      while batch:
        while len(batch) < self.logs.batch_size and not self.log_queue.empty():
          batch.append(self.log_queue.get_nowait())
        try:
          await self.store.insert_logs(batch)
        except Exception:
          log.exception('failed to write task log batch')
        finally:
          self.unstored_logs -= len(batch)
          for _ in batch:
            self.log_queue.task_done()
        batch = [] if self.log_queue.empty() else [self.log_queue.get_nowait()]

  async def prune_logs(self):
    """Apply log retention every `retention_interval`."""
    retention = self.logs.retention.model_dump()
    while True:
      await asyncio.sleep(self.logs.retention_interval)
      try:
        await self.store.prune_logs(retention)
      except Exception:
        log.exception('failed to prune task logs')


def notify(handler: Callable[[T, S], None], event: T, start: S, /):
  """Call one of the recorder's handlers; a failure is logged, never raised."""
  try:
    handler(event, start)
  except Exception:
    log.exception('recorder handler %r failed', handler)
