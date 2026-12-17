"""The task audit: each direct task action over the API (start, restart, stop), who
asked for it and with what.

Stack writes have their own audit (`stack_audit`), with their plans. Direct task
actions skip the plan and confirm, so each one is recorded here, refused ones too,
and the entries outlive the task and its logs.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pydantic
from fastapi import HTTPException
from typing_extensions import Any, Literal

from .store import Store, to_text

TaskAction = Literal['start', 'restart', 'stop']


class TaskAuditEntry(pydantic.BaseModel):
  """One direct action on a task."""

  ts: datetime
  process: str
  id: str
  action: TaskAction
  actor: str
  """Who the caller said it is (the route's `actor`)."""
  door: str | None = None
  """The caller's identity as a front door verified it (`X-TN-Actor`); `None` for a
  local caller."""
  params: dict[str, Any] | None = None
  """What the action was given: a start's or restart's params (`None` keeps the
  current ones), a stop's `purge`."""
  error: str | None = None
  """Why the action was refused, if it was."""


entry_adapter = pydantic.TypeAdapter(TaskAuditEntry)


@asynccontextmanager
async def audited(
  store: Store,
  process: str,
  id: str,
  action: TaskAction,
  /,
  *,
  actor: str,
  door: str | None,
  params: dict[str, Any] | None,
) -> AsyncIterator[None]:
  """Record the action done inside, after it, with why it was refused if it raised."""
  entry = TaskAuditEntry(
    ts=datetime.now(timezone.utc),
    process=process,
    id=id,
    action=action,
    actor=actor,
    door=door,
    params=params,
  )
  try:
    yield
  except BaseException as exc:
    entry.error = refusal(exc)
    raise
  finally:
    await record(store, entry)


def refusal(exc: BaseException, /) -> str:
  """A short reason for `exc`: an HTTP error's message, else the exception's type."""
  if isinstance(exc, HTTPException):
    detail = exc.detail
    if isinstance(detail, dict):
      return str(detail.get('message', detail))
    return str(detail)
  return type(exc).__name__


async def record(store: Store, entry: TaskAuditEntry, /):
  """Append an audit entry."""
  await store.conn.execute(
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
  await store.conn.commit()


async def entries(
  store: Store, process: str, id: str, /, *, limit: int = 50
) -> list[TaskAuditEntry]:
  """A task's newest audit entries, newest first."""
  async with store.conn.execute(
    'SELECT entry FROM task_audit WHERE process=? AND task_id=? ORDER BY id DESC LIMIT ?',
    (process, id, limit),
  ) as cur:
    rows = await cur.fetchall()
  return [entry_adapter.validate_json(row['entry']) for row in rows]
