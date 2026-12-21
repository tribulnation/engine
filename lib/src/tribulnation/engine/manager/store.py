"""Async SQLite store for task snapshots, attempts and logs."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import batched
from pathlib import Path

import aiosqlite
from typing_extensions import Any

from tribulnation.engine.process import TaskInfo
from tribulnation.engine.runtime import LogEntry

from .schema import json_adapter, migrate
from .wire import AttemptData, LogData, TaskHistory

WAL_AUTOCHECKPOINT = 16_000
"""WAL pages (4 KiB) a commit lets accumulate before it checkpoints them: about 64 MB.

SQLite's default of 1000 pages copies the same hot b-tree pages back into the
database every few seconds at the manager's write rate. A larger WAL merges more
rewrites of a page into one checkpoint write."""
JOURNAL_SIZE_LIMIT = 128 * 1024 * 1024
"""Bytes the WAL file is cut back to once a checkpoint restarts it.

Above the steady-state WAL (`WAL_AUTOCHECKPOINT` pages plus the commit that
crosses it), so a normal cycle reuses the file; a WAL that grew past it while a
reader held old pages shrinks again instead of keeping its high-water mark."""

LOG_ROWS_PER_INSERT = 100
"""Log rows in one `INSERT` statement: 800 parameters, within the 999 of SQLite before 3.32."""


async def tune(db: aiosqlite.Connection):
  """Set a manager database to WAL, `synchronous=NORMAL` and the checkpoint settings above.

  With WAL, NORMAL syncs only at checkpoints, not on every commit: a process
  crash loses nothing, an OS crash or power loss can drop the last commits but
  never corrupts the database.
  """
  await db.execute('PRAGMA journal_mode=WAL')
  await db.execute('PRAGMA synchronous=NORMAL')
  await db.execute(f'PRAGMA wal_autocheckpoint={WAL_AUTOCHECKPOINT}')
  await db.execute(f'PRAGMA journal_size_limit={JOURNAL_SIZE_LIMIT}')


@dataclass(frozen=True, kw_only=True)
class AttemptRecord:
  """One attempt of a task, as stored: open until `ended_at` is set."""

  process: str
  id: str
  start: int
  """Explicit start of the task this attempt belongs to, from 1."""
  attempt: int
  """Attempt number within the start, from 1."""
  started_at: datetime
  ended_at: datetime | None = None
  error: str | None = None
  traceback: str | None = None


@dataclass(frozen=True, kw_only=True)
class LogRecord:
  """A log entry with the start of its task, as stored."""

  entry: LogEntry
  start: int | None
  """Explicit start of the task that emitted it; `None` if unknown."""


class Store:
  """Async SQLite store for tasks, attempts and logs."""

  def __init__(self, path: Path | str = 'engine.db'):
    self.path = Path(path)
    self.db: aiosqlite.Connection | None = None

  @property
  def conn(self) -> aiosqlite.Connection:
    """The open connection.

    Raises:
      RuntimeError: if the store isn't open.
    """
    if self.db is None:
      raise RuntimeError('store is not open')
    return self.db

  async def open(self):
    """Connect, migrate the schema, and close out what a previous engine left active.

    The connection is in autocommit mode: each statement commits on its own,
    so no write lock is held across an `await`. Durable State writes run on
    their own thread (`TaskStates`) and would wait out any transaction held
    across an `await`: measured with transactions, log flushes starved them
    (docs: concepts/processes.md#durable-states).
    """
    self.db = await aiosqlite.connect(self.path, isolation_level=None)
    self.db.row_factory = aiosqlite.Row
    await tune(self.db)
    await migrate(self.db)
    stamp = to_text(datetime.now(timezone.utc))
    await self.db.execute(
      """UPDATE tasks SET status='stopped', stopped_at=COALESCE(stopped_at, ?)
         WHERE status IN ('starting', 'waiting', 'running', 'stopping')""",
      (stamp,),
    )
    await self.db.execute(
      'UPDATE task_attempts SET ended_at=? WHERE ended_at IS NULL', (stamp,)
    )

  async def close(self):
    """Close the connection."""
    if self.db is not None:
      await self.db.close()
      self.db = None

  async def __aenter__(self) -> 'Store':
    await self.open()
    return self

  async def __aexit__(self, *_):
    await self.close()

  # Tasks

  async def upsert_task(self, info: TaskInfo, *, start: int):
    """Insert or replace a task's latest snapshot, in its `start`."""
    await self.conn.execute(
      """
      INSERT INTO tasks (process, task_id, params, status, attempt, start,
        stop_reason, error, traceback, started_at, stopped_at)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT (process, task_id) DO UPDATE SET
        params      = excluded.params,
        status      = excluded.status,
        attempt     = excluded.attempt,
        start       = excluded.start,
        stop_reason = excluded.stop_reason,
        error       = excluded.error,
        traceback   = excluded.traceback,
        started_at  = excluded.started_at,
        stopped_at  = excluded.stopped_at
      """,
      (
        info.process,
        info.id,
        info.params.model_dump_json(),
        info.status,
        info.attempt,
        start,
        info.stop_reason,
        info.error,
        info.traceback,
        to_text(info.started_at),
        to_text(info.stopped_at),
      ),
    )

  async def get_task(self, process: str, id: str) -> TaskHistory | None:
    """A stored task, with its log count."""
    async with self.conn.execute(
      """SELECT t.*, (SELECT COUNT(*) FROM task_logs l
           WHERE l.process = t.process AND l.task_id = t.task_id) AS log_count
         FROM tasks t WHERE t.process=? AND t.task_id=?""",
      (process, id),
    ) as cur:
      row = await cur.fetchone()
    return None if row is None else task_row(row)

  async def list_tasks(self, *, status: str | None = None) -> list[TaskHistory]:
    """Stored tasks, newest first, optionally with one status."""
    where, params = ('WHERE t.status=?', (status,)) if status else ('', ())
    async with self.conn.execute(
      f"""SELECT t.*, (SELECT COUNT(*) FROM task_logs l
            WHERE l.process = t.process AND l.task_id = t.task_id) AS log_count
          FROM tasks t {where}
          ORDER BY t.started_at IS NULL, t.started_at DESC""",
      params,
    ) as cur:
      rows = await cur.fetchall()
    return [task_row(row) for row in rows]

  async def last_starts(self) -> dict[tuple[str, str], int]:
    """The latest stored start of every task, by `(process, id)`."""
    async with self.conn.execute(
      """SELECT process, task_id, MAX(start) AS start FROM (
           SELECT process, task_id, start FROM tasks
           UNION ALL SELECT process, task_id, start FROM task_attempts
         ) GROUP BY process, task_id"""
    ) as cur:
      rows = await cur.fetchall()
    return {(row['process'], row['task_id']): row['start'] for row in rows}

  async def delete_task(self, process: str, id: str):
    """Remove a task with its stored durable States, logs and attempts.

    The task row goes last, so a purge cut short can run again.
    """
    await self.conn.execute(
      'DELETE FROM task_state WHERE process=? AND task_id=?', (process, id)
    )
    await self.clear_history(process, id)
    await self.conn.execute(
      'DELETE FROM tasks WHERE process=? AND task_id=?', (process, id)
    )

  # Attempts

  async def upsert_attempt(self, record: AttemptRecord):
    """Insert or update one attempt row."""
    await self.conn.execute(
      """
      INSERT INTO task_attempts
        (process, task_id, start, attempt, started_at, ended_at, error, traceback)
      VALUES (?, ?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT (process, task_id, start, attempt) DO UPDATE SET
        started_at = excluded.started_at,
        ended_at   = excluded.ended_at,
        error      = excluded.error,
        traceback  = excluded.traceback
      """,
      (
        record.process,
        record.id,
        record.start,
        record.attempt,
        to_text(record.started_at),
        to_text(record.ended_at),
        record.error,
        record.traceback,
      ),
    )

  async def get_attempts(self, process: str, id: str) -> list[AttemptData]:
    """Every attempt of every start of a task, newest first, with its log count."""
    # One walk of the task's logs: there is no index to count them per attempt.
    async with self.conn.execute(
      """SELECT start, attempt, COUNT(*) FROM task_logs
         WHERE process=? AND task_id=? GROUP BY start, attempt""",
      (process, id),
    ) as cur:
      counts = {(row[0], row[1]): row[2] for row in await cur.fetchall()}
    async with self.conn.execute(
      """SELECT start, attempt, started_at, ended_at, error, traceback
         FROM task_attempts WHERE process=? AND task_id=?
         ORDER BY start DESC, attempt DESC""",
      (process, id),
    ) as cur:
      rows = await cur.fetchall()
    return [
      AttemptData(
        start=row['start'],
        attempt=row['attempt'],
        started_at=datetime.fromisoformat(row['started_at']),
        ended_at=from_text(row['ended_at']),
        error=row['error'],
        traceback=row['traceback'],
        log_count=counts.get((row['start'], row['attempt']), 0),
      )
      for row in rows
    ]

  async def clear_history(self, process: str, id: str):
    """Delete a task's logs and attempts."""
    await self.conn.execute(
      'DELETE FROM task_logs WHERE process=? AND task_id=?', (process, id)
    )
    await self.conn.execute(
      'DELETE FROM task_attempts WHERE process=? AND task_id=?', (process, id)
    )

  # Logs

  async def insert_logs(self, records: list[LogRecord]):
    """Append log entries, in order, `LOG_ROWS_PER_INSERT` per statement."""
    for chunk in batched(records, LOG_ROWS_PER_INSERT):
      await self.conn.execute(
        f"""INSERT INTO task_logs
              (process, task_id, start, attempt, ts, level, logger, msg)
            VALUES {', '.join(['(?, ?, ?, ?, ?, ?, ?, ?)'] * len(chunk))}""",
        [value for record in chunk for value in log_row(record)],
      )

  async def get_logs(
    self,
    process: str,
    id: str,
    *,
    limit: int,
    before: int | None = None,
    after: int | None = None,
    level: str | None = None,
    start: int | None = None,
    attempt: int | None = None,
  ) -> list[LogData]:
    """The newest `limit` log rows before row `before`, oldest first; with `after`, the oldest `limit` after it.

    Args:
      process: Process name.
      id: Task id.
      limit: Most rows to return.
      before: Only rows with a smaller id, to page back.
      after: Only rows with a larger id, to follow new rows: the first `limit`
        of them rather than the newest.
      level: Only rows of this level.
      start: Only rows of this start.
      attempt: Only rows of this attempt number.
    """
    conditions = ['process=?', 'task_id=?']
    params: list[Any] = [process, id]
    for column, value in (('start', start), ('attempt', attempt)):
      if value is not None:
        conditions.append(f'{column}=?')
        params.append(value)
    if before is not None:
      conditions.append('id<?')
      params.append(before)
    if after is not None:
      conditions.append('id>?')
      params.append(after)
    if level is not None:
      conditions.append('level=?')
      params.append(level.upper())
    params.append(limit)
    order = 'ASC' if after is not None else 'DESC'
    async with self.conn.execute(
      f"""
      SELECT * FROM (
        SELECT id, ts, start, attempt, level, logger, msg FROM task_logs
        WHERE {' AND '.join(conditions)}
        ORDER BY id {order} LIMIT ?
      ) ORDER BY id
      """,
      params,
    ) as cur:
      rows = await cur.fetchall()
    return [
      LogData(
        id=row['id'],
        ts=datetime.fromisoformat(row['ts']),
        start=row['start'],
        attempt=row['attempt'],
        level=row['level'],
        logger=row['logger'],
        msg=row['msg'],
      )
      for row in rows
    ]

  async def prune_logs(self, retention: Mapping[str, int | None]):
    """Keep at most the newest `retention[level]` rows per task and level."""
    capped = {level.upper(): cap for level, cap in retention.items() if cap is not None}
    if not capped:
      return
    async with self.conn.execute(
      'SELECT DISTINCT process, task_id, level FROM task_logs'
    ) as cur:
      rows = await cur.fetchall()
    for row in rows:
      cap = capped.get(row['level'].upper())
      if cap is None:
        continue
      key = (row['process'], row['task_id'], row['level'])
      await self.conn.execute(
        """
        DELETE FROM task_logs
        WHERE process=? AND task_id=? AND level=? AND id <= COALESCE((
          SELECT id FROM task_logs
          WHERE process=? AND task_id=? AND level=?
          ORDER BY id DESC LIMIT 1 OFFSET ?
        ), 0)
        """,
        (*key, *key, cap),
      )


def log_row(record: LogRecord) -> tuple[Any, ...]:
  """Column values of a `task_logs` insert."""
  e = record.entry
  return (
    e.process,
    e.id,
    record.start,
    e.attempt,
    to_text(e.ts),
    e.level,
    e.logger,
    e.msg,
  )


def task_row(row: aiosqlite.Row) -> TaskHistory:
  """A stored task row as its wire shape."""
  params = json_adapter.validate_json(row['params'])
  return TaskHistory(
    process=row['process'],
    id=row['task_id'],
    key=f'{row["process"]}/{row["task_id"]}',
    status=row['status'],
    params=dict(params) if isinstance(params, Mapping) else {},
    attempt=row['attempt'],
    start=row['start'],
    stop_reason=row['stop_reason'],
    error=row['error'],
    traceback=row['traceback'],
    started_at=from_text(row['started_at']),
    stopped_at=from_text(row['stopped_at']),
    log_count=row['log_count'],
  )


def to_text(value: datetime | None) -> str | None:
  """Store a datetime as ISO text."""
  return None if value is None else value.isoformat()


def from_text(value: str | None) -> datetime | None:
  """Read an ISO datetime column."""
  return None if value is None else datetime.fromisoformat(value)
