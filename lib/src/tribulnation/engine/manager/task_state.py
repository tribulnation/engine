"""Durable State values in the engine database's `task_state` table (docs: concepts/processes.md#durable-states)."""

from concurrent.futures import Future, InvalidStateError
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
import asyncio
import logging
import queue
import sqlite3
import threading

from tribulnation.engine.runtime.durable import StateKey

logger = logging.getLogger(__name__)

BUSY_TIMEOUT = 60.0
"""Seconds a write waits for the database's write lock before it's dropped; also how long `close()` waits for the queue."""

UPSERT = """INSERT INTO task_state (process, task_id, name, value, updated_at)
  VALUES (?, ?, ?, ?, ?)
  ON CONFLICT (process, task_id, name) DO UPDATE SET
    value = excluded.value, updated_at = excluded.updated_at"""
DELETE = 'DELETE FROM task_state WHERE process=? AND task_id=? AND name=?'

Write = tuple[str, tuple[str, ...]]
"""A queued statement and its parameters."""


class TaskStates:
  """The durable State values of the tasks a process runs, by `(process, id, name)`.

  The manager or worker that runs a task writes its rows. A write is queued
  and returns at once; one thread applies the queue in order, on its own
  connection, so the event loop never waits for the database. A write waits up
  to `BUSY_TIMEOUT` for the write lock; a write that fails, on a lock or any
  other error, is dropped with an error in the process log (not the task log).
  The database is in WAL mode (`Store.open`) and the writer uses
  `synchronous=NORMAL`: a process crash loses the writes still queued, an OS
  crash can also drop the last applied ones.
  """

  def __init__(self, path: Path | str):
    self.db = sqlite3.connect(path, isolation_level=None)
    """Reads, on the event loop: WAL readers don't wait for writers."""
    self.writer = sqlite3.connect(
      path, isolation_level=None, timeout=BUSY_TIMEOUT, check_same_thread=False
    )
    self.writer.execute('PRAGMA synchronous=NORMAL')
    # Never checkpoint here: the manager's Store connection does.
    self.writer.execute('PRAGMA wal_autocheckpoint=0')
    self.queue: queue.SimpleQueue[Write | Future[None] | None] = queue.SimpleQueue()
    """Writes and `flush()` markers, in order; `None` stops the writer."""
    self.thread = threading.Thread(target=self.apply, name='task-state', daemon=True)
    self.thread.start()

  def get(self, key: StateKey, /) -> str | None:
    """The stored value, if any; a queued write isn't seen until applied."""
    row = self.db.execute(
      'SELECT value FROM task_state WHERE process=? AND task_id=? AND name=?', key
    ).fetchone()
    if row is not None:
      return row[0]

  def __setitem__(self, key: StateKey, value: str, /):
    """Queue storing a value."""
    self.queue.put((UPSERT, (*key, value, datetime.now(timezone.utc).isoformat())))

  def __delitem__(self, key: StateKey, /):
    """Queue removing a stored value."""
    self.queue.put((DELETE, key))

  async def flush(self):
    """Return once every write queued before the call is applied, or dropped on an error."""
    if not self.thread.is_alive():
      return
    marker = Future[None]()
    self.queue.put(marker)
    await asyncio.wrap_future(marker)

  def close(self):
    """Apply the queued writes, waiting up to `BUSY_TIMEOUT`, stop the writer thread and close the connections."""
    if self.thread.is_alive():
      self.queue.put(None)
      self.thread.join(BUSY_TIMEOUT)
      if self.thread.is_alive():
        logger.error(
          'durable State writer still busy at close: about %d queued writes lost',
          self.queue.qsize(),
        )
        self.db.close()
        return
    self.writer.close()
    self.db.close()

  def apply(self):
    """The writer thread: apply queued writes in order until `close()`."""
    while (item := self.queue.get()) is not None:
      if isinstance(item, Future):
        with suppress(InvalidStateError):  # its flush() was cancelled
          item.set_result(None)
      else:
        self.execute(*item)

  def execute(self, sql: str, params: tuple[str, ...]):
    """Apply one write; log and drop it on an error, a lock held past `BUSY_TIMEOUT` included."""
    try:
      self.writer.execute(sql, params)
    except Exception:
      logger.exception('durable State write of %r dropped', params[:3])
