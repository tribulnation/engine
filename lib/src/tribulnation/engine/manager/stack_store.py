"""SQLite persistence of stacks and their audit log, on the manager store's connection."""

from dataclasses import replace
from datetime import datetime

import pydantic

from tribulnation.engine.stacks.model import AuditEntry, StackSpec, StackState

from .store import Store, from_text, to_text

spec_adapter = pydantic.TypeAdapter(StackSpec)
audit_adapter = pydantic.TypeAdapter(AuditEntry)


class StackStore:
  """Stacks as stored: spec, status and when they were applied; and their audit log.

  Drift and live tasks aren't stored: the reconcile loop computes them.
  """

  def __init__(self, store: Store):
    self.store = store

  async def load(self) -> list[StackState]:
    """Every stored stack, by name.

    A stack `paused` by an older engine, whose pause kept its tasks running
    (its last `pause` entry has no plan), loads as `detached`: the engine
    doesn't know what runs of it, and a `paused` stack has its tasks stopped.
    """
    async with self.store.conn.execute('SELECT * FROM stacks ORDER BY name') as cur:
      rows = await cur.fetchall()
    states = [
      StackState(
        spec=spec_adapter.validate_json(row['spec']),
        status=row['status'],
        reason=row['reason'],
        applied_at=from_text(row['applied_at']),
        applied_by=row['applied_by'],
        updated_at=from_text(row['updated_at']),
      )
      for row in rows
    ]
    return [
      replace(state, status='detached')
      if state.status == 'paused' and await self.legacy_pause(state.spec.name)
      else state
      for state in states
    ]

  async def legacy_pause(self, name: str) -> bool:
    """Whether a stack's last `pause` entry has no plan, or it has none."""
    async with self.store.conn.execute(
      "SELECT entry FROM stack_audit WHERE stack=? AND action='pause' "
      'ORDER BY id DESC LIMIT 1',
      (name,),
    ) as cur:
      row = await cur.fetchone()
    return row is None or audit_adapter.validate_json(row['entry']).plan is None

  async def save(self, state: StackState, *, now: datetime):
    """Insert or replace a stack's spec and status."""
    await self.store.conn.execute(
      """
      INSERT INTO stacks (name, spec, status, reason, applied_at, applied_by, updated_at)
      VALUES (?, ?, ?, ?, ?, ?, ?)
      ON CONFLICT (name) DO UPDATE SET
        spec       = excluded.spec,
        status     = excluded.status,
        reason     = excluded.reason,
        applied_at = excluded.applied_at,
        applied_by = excluded.applied_by,
        updated_at = excluded.updated_at
      """,
      (
        state.spec.name,
        spec_adapter.dump_json(state.spec).decode(),
        state.status,
        state.reason,
        to_text(state.applied_at),
        state.applied_by,
        to_text(now),
      ),
    )

  async def delete(self, name: str):
    """Remove a stack; its audit log stays."""
    await self.store.conn.execute('DELETE FROM stacks WHERE name=?', (name,))

  async def record(self, entry: AuditEntry):
    """Append an audit entry."""
    await self.store.conn.execute(
      'INSERT INTO stack_audit (stack, ts, actor, action, entry) VALUES (?, ?, ?, ?, ?)',
      (
        entry.stack,
        to_text(entry.ts),
        entry.actor,
        entry.action,
        audit_adapter.dump_json(entry).decode(),
      ),
    )

  async def audit(
    self, name: str | None = None, *, limit: int = 50
  ) -> list[AuditEntry]:
    """The newest audit entries of the stack `name`, or of every stack, newest first."""
    where, args = ('', ()) if name is None else ('WHERE stack=? ', (name,))
    order = 'ts DESC, id DESC' if name is None else 'id DESC'
    async with self.store.conn.execute(
      f'SELECT entry FROM stack_audit {where}ORDER BY {order} LIMIT ?',
      (*args, limit),
    ) as cur:
      rows = await cur.fetchall()
    return [audit_adapter.validate_json(row['entry']) for row in rows]
