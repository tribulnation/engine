"""Metrics storage: a separate sqlite file, `<db stem>.metrics.db`, with tiers, rollup and prune."""

from collections.abc import Iterable
from pathlib import Path
import asyncio
import json
import logging
import time

import aiosqlite
from typing_extensions import Any

from tribulnation.engine.config import DaemonConfig
from tribulnation.engine.metrics import buckets

from .metrics_window import Win
from .store import tune

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS metric_series (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  host TEXT NOT NULL,
  process TEXT NOT NULL DEFAULT '',
  metric TEXT NOT NULL,
  def_hash TEXT NOT NULL,
  task_id TEXT NOT NULL,
  account TEXT NOT NULL,
  venue TEXT NOT NULL,
  market TEXT NOT NULL,
  extra TEXT NOT NULL DEFAULT '',
  range TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL,
  meta TEXT,
  UNIQUE (host, process, metric, def_hash, task_id, account, venue, market, extra, range)
);
CREATE TABLE IF NOT EXISTS metric_defs (
  metric TEXT NOT NULL,
  process TEXT NOT NULL,
  def_hash TEXT NOT NULL,
  def TEXT NOT NULL,
  seen_at REAL NOT NULL,
  PRIMARY KEY (metric, process, def_hash)
);
CREATE TABLE IF NOT EXISTS metric_points (
  series INTEGER NOT NULL,
  tier INTEGER NOT NULL,
  ts INTEGER NOT NULL,
  n INTEGER NOT NULL,
  sum REAL NOT NULL,
  min REAL,
  max REAL,
  last REAL,
  buckets BLOB,
  PRIMARY KEY (tier, ts, series)
) WITHOUT ROWID;
"""

SeriesKey = tuple[str, str, str, str, str, str, str, str, str, str]
"""(host, metric, def_hash, task_id, account, venue, market, extra, range, process); absent labels are ''.

`host` is the OS process (`manager`, `w<N>`), `process` the process name of the
task ('' for host scope). `range` is a linear histogram's
resolved `lo,hi`. The key keeps `process` last so indexes stay put."""
COLUMNS = (
  'host, metric, def_hash, task_id, account, venue, market, extra, range, process'
)
OLD = ('metric_points', 'metric_defs', 'metric_series')
"""Tables dropped when the file predates never-reused series ids or the (tier, ts, series) key (the metrics file is deletable alone)."""

PRUNE_BATCH = 5000
SWEEP_INTERVAL = 3600.0
"""Seconds between scans for series left without points: a scan reads every point."""
YIELD_ROWS = 500
"""Rows merged on the loop between yields."""
WRITE_CHUNK = 1000
"""Rolled-up windows per write: each write packs its rows on the loop."""
LIVE = '(n > 0 OR last IS NOT NULL)'
"""A stored window that `Win.add` doesn't skip."""

MetricsConfig = DaemonConfig.MetricsConfig


def metrics_path(db: Path | str, /) -> str:
  """`engine.db` -> `engine.metrics.db`; `:memory:` stays in memory."""
  if str(db) == ':memory:':
    return ':memory:'
  path = Path(db)
  return str(path.with_name(f'{path.stem}.metrics.db'))


class MetricsStore:
  """The metrics file: series, definitions and points per tier, on its own connection."""

  def __init__(self, path: Path | str, config: MetricsConfig | None = None):
    self.path = str(path)
    self.config = config or MetricsConfig()
    self.db: aiosqlite.Connection | None = None
    self.ids: dict[SeriesKey, int] = {}
    self.keys: dict[int, tuple[SeriesKey, str]] = {}
    """Series id -> (key, kind)."""
    self.meta: dict[int, dict[str, Any]] = {}
    """Series id -> resolved bands, every, set_at and quote, as last saved."""
    self.swept = -float('inf')
    """When prune last scanned for series without points."""

  @property
  def tiers(self) -> list[tuple[int, int]]:
    """(step, keep) per tier, finest first."""
    return [(t.step, t.keep) for t in self.config.tiers]

  @property
  def conn(self) -> aiosqlite.Connection:
    if self.db is None:
      raise RuntimeError('metrics store is not open')
    return self.db

  async def open(self):
    self.db = await aiosqlite.connect(self.path)
    await tune(self.db)
    series = await self.scalar(
      "SELECT sql FROM sqlite_master WHERE name='metric_series'"
    )
    async with self.db.execute('PRAGMA table_info(metric_points)') as cursor:
      key = [name for _, name in sorted([(r[5], r[1]) async for r in cursor if r[5]])]
    if (series and 'AUTOINCREMENT' not in series) or (
      key and key != ['tier', 'ts', 'series']
    ):
      log.warning('metrics store %s has an older layout: history reset', self.path)
      for table in OLD:
        await self.db.execute(f'DROP TABLE IF EXISTS {table}')
    # An older release rebuilds its (tier, ts) index on this layout after a rollback.
    await self.db.execute('DROP INDEX IF EXISTS metric_points_tier_ts')
    await self.db.executescript(SCHEMA)
    await self.db.commit()
    async with self.db.execute(
      f'SELECT id, {COLUMNS}, kind, meta FROM metric_series'
    ) as cursor:
      async for id, *key, kind, meta in cursor:
        self.ids[tuple(key)] = id  # type: ignore[index]
        self.keys[id] = (tuple(key), kind)  # type: ignore[assignment]
        if meta:
          self.meta[id] = json.loads(meta)

  async def close(self):
    if self.db is not None:
      await self.db.close()
      self.db = None

  # Series and definitions

  async def series_id(self, key: SeriesKey, kind: str) -> int | None:
    """The id of a series, created on first sight; None past `max_series` (see `evict`)."""
    if (id := self.ids.get(key)) is not None:
      return id
    if len(self.ids) >= self.config.max_series:
      return None
    cursor = await self.conn.execute(
      f"""INSERT INTO metric_series ({COLUMNS}, kind)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT DO UPDATE SET kind=excluded.kind RETURNING id""",
      (*key, kind),
    )
    row = await cursor.fetchone()
    await cursor.close()
    await self.conn.commit()
    assert row is not None
    id = int(row[0])
    self.ids[key] = id
    self.keys[id] = (key, kind)
    return id

  async def save_meta(self, updates: dict[int, dict[str, Any]]):
    """Keep each series' resolved bands, every, set_at and quote on its row."""
    if updates:
      await self.conn.executemany(
        'UPDATE metric_series SET meta=? WHERE id=?',
        [(json.dumps(meta), id) for id, meta in updates.items()],
      )
      await self.conn.commit()
      self.meta.update(updates)

  async def save_def(
    self, metric: str, process: str, def_hash: str, data: dict[str, Any]
  ):
    await self.conn.execute(
      'INSERT OR REPLACE INTO metric_defs VALUES (?, ?, ?, ?, ?)',
      (metric, process, def_hash, json.dumps(data), time.time()),
    )
    await self.conn.commit()

  async def load_defs(self) -> dict[tuple[str, str], dict[str, Any]]:
    """Stored definitions by (metric id, def_hash), oldest seen first: history stays readable after unload."""
    defs: dict[tuple[str, str], dict[str, Any]] = {}
    async with self.conn.execute(
      'SELECT metric, def_hash, def FROM metric_defs ORDER BY seen_at'
    ) as cursor:
      async for metric, def_hash, data in cursor:
        defs.pop((metric, def_hash), None)  # re-insert: the dict keeps seen order
        defs[metric, def_hash] = json.loads(data)
    return defs

  # Points

  async def write(self, tier: int, points: Iterable[tuple[int, int, Win]]):
    """Insert or replace (series, ts, window) points of a tier: idempotent."""
    rows = [(series, tier, ts, *win.db()) for series, ts, win in points]
    if rows:
      await self.conn.executemany(
        'INSERT OR REPLACE INTO metric_points VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', rows
      )
      await self.conn.commit()

  async def points(
    self, tier: int, start: float, end: float, series: Iterable[int] | None = None
  ) -> list[tuple[int, int, Win]]:
    """(series, ts, window) of a tier with `start <= ts < end`, in ts order."""
    sql = 'SELECT series, ts, n, sum, min, max, last, buckets FROM metric_points WHERE tier=? AND ts>=? AND ts<?'
    args: list[Any] = [tier, start, end]
    if series is not None:
      ids = list(series)
      if not ids:
        return []
      sql += f' AND series IN ({",".join("?" * len(ids))})'
      args += ids
    found: list[tuple[int, int, Win]] = []
    async with self.conn.execute(sql + ' ORDER BY ts', args) as cursor:
      async for sid, ts, n, total, lo, hi, last, blob in cursor:
        found.append((sid, ts, Win.of_db(n, total, lo, hi, last, blob)))
        if len(found) % 2000 == 0:
          await asyncio.sleep(0)
    return found

  async def rollup(self, finer: int, coarser: int, start: int):
    """Aggregate the `finer` windows of `[start, start + coarser)` into one `coarser` window per series.

    n, sum, min, max and last are aggregated by sqlite, off the loop; only
    histogram buckets are merged here, streamed with a yield every few
    hundred rows, so an hourly rollup at `max_series` doesn't stall the loop.
    """
    end = start + coarser
    merged: dict[int, Win] = {}
    # last is the latest non-empty window's, as Win.merge keeps it: with a lone MAX,
    # sqlite takes the bare `last` from the row holding it.
    async with self.conn.execute(
      f"""SELECT series, MAX(ts), last FROM metric_points
         WHERE tier = ? AND ts >= ? AND ts < ? AND {LIVE} GROUP BY series""",
      (finer, start, end),
    ) as cursor:
      lasts = {sid: last async for sid, _, last in cursor}
    # A window with n = 0 and no last is empty (Win.add skips it), but its series still gets a window.
    async with self.conn.execute(
      f"""SELECT series, SUM(CASE WHEN {LIVE} THEN n ELSE 0 END),
           SUM(CASE WHEN {LIVE} THEN sum ELSE 0 END),
           MIN(CASE WHEN {LIVE} THEN min END), MAX(CASE WHEN {LIVE} THEN max END)
         FROM metric_points WHERE tier = ? AND ts >= ? AND ts < ? GROUP BY series""",
      (finer, start, end),
    ) as cursor:
      async for sid, n, total, lo, hi in cursor:
        merged[sid] = Win.of_db(n, total, lo, hi, lasts.get(sid), None)
    async with self.conn.execute(
      f"""SELECT series, buckets FROM metric_points
         WHERE tier = ? AND ts >= ? AND ts < ? AND buckets IS NOT NULL AND {LIVE}""",
      (finer, start, end),
    ) as cursor:
      rows = 0
      async for sid, blob in cursor:
        win = merged.get(sid)
        if win is not None and (pairs := buckets.unpack(blob)):
          if win.buckets is None:
            win.buckets = {}
          buckets.merge(win.buckets, pairs)
        rows += 1
        if rows % YIELD_ROWS == 0:
          await asyncio.sleep(0)
    items = list(merged.items())
    for i in range(0, len(items), WRITE_CHUNK):
      await self.write(
        coarser, ((sid, start, win) for sid, win in items[i : i + WRITE_CHUNK])
      )
    return len(merged)

  async def reroll(self, now: float):
    """Roll every coarser bucket from the latest one stored up to `now`, e.g. after a restart.

    Starts from the data, not from `now`: after downtime, the buckets before
    shutdown are rolled too. Only buckets with finer points are written.
    """
    for (finer, _), (coarser, _) in zip(self.tiers, self.tiers[1:]):
      latest = await self.scalar(
        'SELECT MAX(ts) FROM metric_points WHERE tier=?', coarser
      )
      start = -1 if latest is None else int(latest)
      async with self.conn.execute(
        'SELECT DISTINCT ts / ? * ? FROM metric_points WHERE tier=? AND ts>=? AND ts<?',
        (coarser, coarser, finer, start, now + coarser),
      ) as cursor:
        buckets = sorted([int(b) async for (b,) in cursor])
      for bucket in buckets:
        await self.rollup(finer, coarser, bucket)

  async def scalar(self, sql: str, *args: Any) -> Any:
    async with self.conn.execute(sql, args) as cursor:
      row = await cursor.fetchone()
    return None if row is None else row[0]

  async def prune(
    self, now: float, keep: 'set[int] | frozenset[int]' = frozenset()
  ) -> list[int]:
    """Delete points past each tier's `keep`, in batches, then (hourly) series left without points.

    Args:
      keep: Series ids to keep even without points (live, not yet written).

    Returns the deleted series ids: `max_series` counts series with points only.
    """
    for step, tier_keep in self.tiers:
      await self.delete_points('tier=? AND ts<?', step, now - tier_keep)
    if now - self.swept < SWEEP_INTERVAL:
      return []
    self.swept = now
    async with self.conn.execute(
      'SELECT id FROM metric_series WHERE id NOT IN (SELECT series FROM metric_points)'
    ) as cursor:
      gone = [int(id) async for (id,) in cursor if id not in keep]
    await self.delete(gone)
    return gone

  async def evict(self, before: float, keep: set[int]) -> list[int]:
    """Delete the series with no point in the coarsest tier from `before` on, but those in `keep`.

    The coarsest tier holds every series' history up to the last roll, so
    `keep` must hold the series with a row since. Only the series rows go:
    their points are past every reader and expire with their tiers (ids are
    never reused). Returns the deleted ids.
    """
    step, _ = self.tiers[-1]
    async with self.conn.execute(
      'SELECT DISTINCT series FROM metric_points WHERE tier=? AND ts>=?',
      (step, before - step),
    ) as cursor:
      keep = keep | {int(id) async for (id,) in cursor}
    gone = [id for id in self.keys if id not in keep]
    await self.delete(gone)
    return gone

  async def delete_points(self, where: str, *args: Any):
    """Delete the points matching `where` in batches, yielding between them."""
    while True:
      cursor = await self.conn.execute(
        f"""DELETE FROM metric_points WHERE (tier, ts, series) IN (
             SELECT tier, ts, series FROM metric_points WHERE {where} LIMIT ?)""",
        (*args, PRUNE_BATCH),
      )
      await self.conn.commit()
      if cursor.rowcount < PRUNE_BATCH:
        break
      await asyncio.sleep(0)

  async def delete(self, ids: list[int]):
    """Delete series rows and forget them."""
    if ids:
      await self.conn.executemany(
        'DELETE FROM metric_series WHERE id=?', [(id,) for id in ids]
      )
      await self.conn.commit()
      for id in ids:
        key, _ = self.keys.pop(id)
        self.ids.pop(key, None)
        self.meta.pop(id, None)
