"""The task audit: each direct task action over the API (start, restart, stop), who
asked for it and with what.

Stack writes have their own audit (`stack_audit`), with their plans. Direct task
actions skip the plan and confirm, so each one is recorded here as it arrives,
then updated with how it ended. The entries outlive the task, its logs and a purge;
the newest `KEEP` are kept.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging

import pydantic
from fastapi import Header, HTTPException
from typing_extensions import Annotated, Any, Literal

from .scopes import HEADER
from .store import Store, to_text

logger = logging.getLogger(__name__)

TaskAction = Literal['start', 'restart', 'stop']

KEEP = 20_000
"""How many entries the audit keeps, newest first."""

PARAMS_LIMIT = 4096
"""Params larger than this, as JSON, are recorded by size only."""


@dataclass(frozen=True)
class Caller:
  """Who asks for a direct task action."""

  label: str
  """The route's `actor`, as the caller named itself."""
  door: str | None
  """The caller's identity as a front door verified it; `None` for a local caller."""

  @property
  def actor(self) -> str:
    """The actor the runtime and the task log see: the label, plus the door identity
    when there is one, so a remote caller can't pass as `runtime` or `config`."""
    return self.label if self.door is None else f'{self.label} via {self.door}'


def caller(
  actor: str = 'api',
  scopes: Annotated[str | None, Header(alias=HEADER, include_in_schema=False)] = None,
  door: Annotated[
    str | None, Header(alias='x-tn-actor', include_in_schema=False)
  ] = None,
) -> Caller:
  """FastAPI dependency: the caller of a task route.

  `X-TN-Actor` counts only with `X-TN-Scopes`, which only a front door sets (after
  dropping any copies the client sent); a local caller's copy is ignored.
  """
  if scopes is None:
    return Caller(label=actor, door=None)
  return Caller(label=actor, door=door or 'unknown')


class TaskAuditEntry(pydantic.BaseModel):
  """One direct action on a task."""

  ts: datetime
  """When it was asked for."""
  process: str
  id: str
  action: TaskAction
  actor: str
  """Who the caller said it is (the route's `actor`)."""
  door: str | None = None
  """The caller's identity as a front door verified it; `None` for a local caller."""
  params: dict[str, Any] | None = None
  """What the action was given: a start's or restart's params (`None` keeps the
  current ones), a stop's `purge`. Over `PARAMS_LIMIT`: `{"bytes": <size>}`."""
  outcome: Literal['pending', 'done', 'refused'] = 'pending'
  """`pending` until the action ends; it stays so if the engine stopped meanwhile."""
  error: str | None = None
  """Why the action was refused, if it was."""


entry_adapter = pydantic.TypeAdapter(TaskAuditEntry)


def bounded(params: dict[str, Any] | None, /) -> dict[str, Any] | None:
  """`params`, or only their size if they are over `PARAMS_LIMIT`."""
  if params is None:
    return None
  size = len(json.dumps(params, default=str))
  return params if size <= PARAMS_LIMIT else {'bytes': size}


@asynccontextmanager
async def audited(
  store: Store,
  process: str,
  id: str,
  action: TaskAction,
  who: Caller,
  /,
  *,
  params: dict[str, Any] | None,
) -> AsyncIterator[None]:
  """Record the action before it runs, and its outcome after.

  The first write fails closed for a start or restart: without its record, the
  action doesn't run. A stop always goes through: its failed record is logged.
  A failed outcome write is logged and never replaces the action's own result.
  """
  entry = TaskAuditEntry(
    ts=datetime.now(timezone.utc),
    process=process,
    id=id,
    action=action,
    actor=who.label,
    door=who.door,
    params=bounded(params),
  )
  try:
    row = await insert(store, entry)
  except Exception:
    if action != 'stop':
      raise
    logger.exception(
      'task audit: stop %s/%s by %s not recorded; stopping anyway',
      process,
      id,
      who.actor,
    )
    row = None
  try:
    yield
    entry.outcome = 'done'
  except BaseException as exc:
    entry.outcome, entry.error = 'refused', refusal(exc)
    raise
  finally:
    try:
      if row is not None:
        await update(store, row, entry)
    except Exception:
      logger.exception(
        'task audit: outcome of %s %s/%s not recorded', action, process, id
      )


def refusal(exc: BaseException, /) -> str:
  """A short reason for `exc`: an HTTP error's message, else the exception's type."""
  if isinstance(exc, HTTPException):
    detail = exc.detail
    if isinstance(detail, dict):
      return str(detail.get('message', detail))
    return str(detail)
  return type(exc).__name__


async def insert(store: Store, entry: TaskAuditEntry, /) -> int:
  """Append an entry, drop those past `KEEP`, and return its row id."""
  cur = await store.conn.execute(
    'INSERT INTO task_audit (process, task_id, ts, actor, action, entry) '
    'VALUES (?, ?, ?, ?, ?, ?)',
    (
      entry.process,
      entry.id,
      to_text(entry.ts),
      entry.actor,
      entry.action,
      entry_adapter.dump_json(entry).decode(),
    ),
  )
  row = cur.lastrowid
  assert row is not None
  await store.conn.execute('DELETE FROM task_audit WHERE id <= ?', (row - KEEP,))
  return row


async def update(store: Store, row: int, entry: TaskAuditEntry, /):
  """Store an entry's outcome."""
  await store.conn.execute(
    'UPDATE task_audit SET entry=? WHERE id=?',
    (entry_adapter.dump_json(entry).decode(), row),
  )


async def entries(
  store: Store, key: tuple[str, str] | None = None, /, *, limit: int = 50
) -> list[TaskAuditEntry]:
  """The newest audit entries of the task `key` (process, id), or of every task, newest first."""
  where = '' if key is None else 'WHERE process=? AND task_id=? '
  order = 'ts DESC, id DESC' if key is None else 'id DESC'
  async with store.conn.execute(
    f'SELECT entry FROM task_audit {where}ORDER BY {order} LIMIT ?',
    (*(key or ()), limit),
  ) as cur:
    rows = await cur.fetchall()
  return [entry_adapter.validate_json(row['entry']) for row in rows]
