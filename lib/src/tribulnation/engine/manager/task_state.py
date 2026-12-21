"""Durable State values in the engine database's `task_state` table (docs: concepts/processes.md#durable-states)."""

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from tribulnation.engine.runtime.durable import StateKey


class TaskStates:
  """The durable State values of the tasks a process runs, by `(process, id, name)`.

  The manager or worker that runs a task writes its rows. Each write commits
  before returning, on a blocking connection, so a durable `set()` is stored
  when it returns. The database is in WAL mode (`Store.open`) and this
  connection uses `synchronous=NORMAL`: a process crash loses nothing, an OS
  crash can drop the last writes. Writes from the manager and other workers
  wait for each other up to SQLite's default 5 s busy timeout.
  """

  def __init__(self, path: Path | str):
    self.db = sqlite3.connect(path, isolation_level=None)
    self.db.execute('PRAGMA synchronous=NORMAL')
    # Never checkpoint here, on the event loop: the manager's Store connection does.
    self.db.execute('PRAGMA wal_autocheckpoint=0')

  def get(self, key: StateKey, /) -> str | None:
    """The stored value, if any."""
    row = self.db.execute(
      'SELECT value FROM task_state WHERE process=? AND task_id=? AND name=?', key
    ).fetchone()
    if row is not None:
      return row[0]

  def __setitem__(self, key: StateKey, value: str, /):
    """Store a value."""
    self.db.execute(
      """INSERT INTO task_state (process, task_id, name, value, updated_at)
         VALUES (?, ?, ?, ?, ?)
         ON CONFLICT (process, task_id, name) DO UPDATE SET
           value = excluded.value, updated_at = excluded.updated_at""",
      (*key, value, datetime.now(timezone.utc).isoformat()),
    )

  def __delitem__(self, key: StateKey, /):
    """Remove a stored value."""
    self.db.execute(
      'DELETE FROM task_state WHERE process=? AND task_id=? AND name=?', key
    )

  def close(self):
    """Close the connection."""
    self.db.close()
