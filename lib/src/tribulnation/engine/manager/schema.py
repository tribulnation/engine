"""SQLite schema of the manager store, and migrations of older databases.

The schema version lives in `PRAGMA user_version`. Version 0 is either an empty
database or one written by the pre-v2 runtime (tasks keyed by `run_id`, with
`worker`, `args`, `state` and `attempt_count` columns). Version 1 numbers
attempts per task only; version 2 adds the start number, so `(process, task_id,
start, attempt)` identifies an attempt across explicit starts. Version 3 adds
stacks and their audit log; older databases only gain the new tables.

Tables added since (`task_audit`, `task_state`) need no new version: every
start creates the missing ones, and an older engine opening the database
ignores them. Nor do dropped indexes (`idx_task_logs_attempt`): an older engine
creates them again.
"""

from collections.abc import Mapping

import aiosqlite
import pydantic

VERSION = 3

SCHEMA = """\
CREATE TABLE IF NOT EXISTS tasks (
    process     TEXT NOT NULL,
    task_id     TEXT NOT NULL,
    params      TEXT NOT NULL,
    status      TEXT NOT NULL,
    attempt     INTEGER NOT NULL DEFAULT 0,
    start       INTEGER NOT NULL DEFAULT 1,
    stop_reason TEXT,
    error       TEXT,
    traceback   TEXT,
    started_at  TEXT,
    stopped_at  TEXT,
    PRIMARY KEY (process, task_id)
);

CREATE TABLE IF NOT EXISTS task_logs (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    process TEXT NOT NULL,
    task_id TEXT NOT NULL,
    start   INTEGER,
    attempt INTEGER,
    ts      TEXT NOT NULL,
    level   TEXT NOT NULL,
    logger  TEXT NOT NULL,
    msg     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_task_logs_task
    ON task_logs (process, task_id, id);

CREATE INDEX IF NOT EXISTS idx_task_logs_task_level
    ON task_logs (process, task_id, level, id);

DROP INDEX IF EXISTS idx_task_logs_attempt;

CREATE TABLE IF NOT EXISTS task_attempts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    process    TEXT NOT NULL,
    task_id    TEXT NOT NULL,
    start      INTEGER NOT NULL,
    attempt    INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    ended_at   TEXT,
    error      TEXT,
    traceback  TEXT,
    UNIQUE (process, task_id, start, attempt)
);

CREATE TABLE IF NOT EXISTS stacks (
    name       TEXT PRIMARY KEY,
    spec       TEXT NOT NULL,
    status     TEXT NOT NULL,
    reason     TEXT,
    applied_at TEXT,
    applied_by TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stack_audit (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    stack  TEXT NOT NULL,
    ts     TEXT NOT NULL,
    actor  TEXT NOT NULL,
    action TEXT NOT NULL,
    entry  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_stack_audit_stack
    ON stack_audit (stack, id);

CREATE INDEX IF NOT EXISTS idx_stack_audit_ts
    ON stack_audit (ts, id);

CREATE TABLE IF NOT EXISTS task_audit (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    process TEXT NOT NULL,
    task_id TEXT NOT NULL,
    ts      TEXT NOT NULL,
    actor   TEXT NOT NULL,
    action  TEXT NOT NULL,
    entry   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_task_audit_task
    ON task_audit (process, task_id, id);

CREATE INDEX IF NOT EXISTS idx_task_audit_ts
    ON task_audit (ts, id);

CREATE TABLE IF NOT EXISTS task_state (
    process    TEXT NOT NULL,
    task_id    TEXT NOT NULL,
    name       TEXT NOT NULL,
    value      TEXT NOT NULL,
    PRIMARY KEY (process, task_id, name)
);
"""

TABLES = {
  statement.split()[5]: statement.strip()
  for statement in SCHEMA.split(';')
  if statement.strip().startswith('CREATE TABLE')
}
"""`CREATE TABLE` statements by table name, for migrations that rebuild a table."""

json_adapter = pydantic.TypeAdapter(object)


async def migrate(db: aiosqlite.Connection):
  """Bring the database to `VERSION`, in one transaction.

  Raises:
    RuntimeError: if the database was written by a newer schema.
  """
  version = await user_version(db)
  if version > VERSION:
    raise RuntimeError(
      f'engine database schema v{version} is newer than this engine (v{VERSION})'
    )
  if version == VERSION:
    await db.executescript(SCHEMA)
    return
  await db.execute('BEGIN')
  try:
    if version < 1 and await columns(db, 'tasks'):
      await migrate_legacy(db)
    await migrate_starts(db)
    for statement in SCHEMA.split(';'):
      if statement.strip():
        await db.execute(statement)
    await db.execute(f'PRAGMA user_version = {VERSION}')
    await db.commit()
  except BaseException:
    await db.rollback()
    raise


async def user_version(db: aiosqlite.Connection) -> int:
  """The stored schema version."""
  async with db.execute('PRAGMA user_version') as cur:
    row = await cur.fetchone()
  return 0 if row is None else int(row[0])


async def columns(db: aiosqlite.Connection, table: str) -> set[str]:
  """Column names of a table; empty if it doesn't exist."""
  async with db.execute(f'PRAGMA table_info({table})') as cur:
    rows = await cur.fetchall()
  return {row[1] for row in rows}


async def migrate_legacy(db: aiosqlite.Connection):
  """Version 0 → 1: rename `run_id` to `task_id`, rebuild `tasks` for the `TaskInfo` fields.

  `args` becomes `params`, normalized to a JSON object; `worker` and `state` are
  dropped; `started_at` becomes nullable. Logs gain a nullable `attempt`.
  """
  logs = await columns(db, 'task_logs')
  if 'run_id' in logs:
    await db.execute('ALTER TABLE task_logs RENAME COLUMN run_id TO task_id')
  if logs and 'attempt' not in logs:
    await db.execute('ALTER TABLE task_logs ADD COLUMN attempt INTEGER')
  attempts = await columns(db, 'task_attempts')
  if 'run_id' in attempts:
    await db.execute('ALTER TABLE task_attempts RENAME COLUMN run_id TO task_id')
  if attempts and 'traceback' not in attempts:
    await db.execute('ALTER TABLE task_attempts ADD COLUMN traceback TEXT')

  old = await columns(db, 'tasks')
  if 'run_id' not in old:
    return

  def column(name: str, fallback: str = 'NULL') -> str:
    """The legacy column if present, else a constant."""
    return name if name in old else fallback

  await db.execute('ALTER TABLE tasks RENAME TO tasks_legacy')
  await db.execute(TABLES['tasks'])
  await db.execute(
    f"""
    INSERT INTO tasks
      (process, task_id, params, status, attempt, error, started_at, stopped_at)
    SELECT process, run_id, {column('args', "'{}'")}, status,
      {column('attempt_count', '0')}, {column('error')}, {column('started_at')},
      {column('stopped_at')}
    FROM tasks_legacy
    """
  )
  await db.execute('DROP TABLE tasks_legacy')
  async with db.execute('SELECT process, task_id, params FROM tasks') as cur:
    rows = await cur.fetchall()
  for process, task_id, params in rows:
    normalized = legacy_params(params)
    if normalized != params:
      await db.execute(
        'UPDATE tasks SET params=? WHERE process=? AND task_id=?',
        (normalized, process, task_id),
      )


async def migrate_starts(db: aiosqlite.Connection):
  """Version 1 → 2: number starts; what was stored so far is start 1.

  Tasks get `start` (1). Attempts are rebuilt to be unique per start, all in
  start 1. Logs get a nullable `start`: 1 where their task still exists, else
  `None`. Tables that don't exist yet are left to `SCHEMA`.
  """
  tasks = await columns(db, 'tasks')
  if tasks and 'start' not in tasks:
    await db.execute('ALTER TABLE tasks ADD COLUMN start INTEGER NOT NULL DEFAULT 1')
  logs = await columns(db, 'task_logs')
  if logs and 'start' not in logs:
    await db.execute('ALTER TABLE task_logs ADD COLUMN start INTEGER')
    await db.execute(
      """UPDATE task_logs SET start = 1 WHERE EXISTS (
           SELECT 1 FROM tasks t
           WHERE t.process = task_logs.process AND t.task_id = task_logs.task_id)"""
    )
  attempts = await columns(db, 'task_attempts')
  if attempts and 'start' not in attempts:
    await db.execute('ALTER TABLE task_attempts RENAME TO task_attempts_v1')
    await db.execute('DROP INDEX IF EXISTS idx_task_attempts_task')
    await db.execute(TABLES['task_attempts'])
    await db.execute(
      """INSERT INTO task_attempts
           (process, task_id, start, attempt, started_at, ended_at, error, traceback)
         SELECT process, task_id, 1, attempt, started_at, ended_at, error, traceback
         FROM task_attempts_v1 ORDER BY id"""
    )
    await db.execute('DROP TABLE task_attempts_v1')


def legacy_params(raw: str) -> str:
  """Normalize stored legacy args to a JSON object.

  Older rows hold `{"args": [...], "kwargs": {...}}`, a list of positional
  args, or the params object itself; only keyword params survive.
  """
  try:
    value = json_adapter.validate_json(raw)
  except pydantic.ValidationError:
    return '{}'
  if isinstance(value, Mapping) and ('args' in value or 'kwargs' in value):
    kwargs = value.get('kwargs')
    value = dict(kwargs) if isinstance(kwargs, Mapping) else {}
  if not isinstance(value, Mapping):
    value = {}
  return json_adapter.dump_json(dict(value)).decode()
