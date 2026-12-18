"""Metrics storage: windows, tiers, rollup, prune, max_series and the sink."""

import logging
import sqlite3

import pytest
import pytest_asyncio

from tribulnation.engine.config import DaemonConfig
from tribulnation.engine.manager.metrics_sink import MetricsSink
from tribulnation.engine.manager.metrics_store import MetricsStore, metrics_path
from tribulnation.engine.manager.store import JOURNAL_SIZE_LIMIT, WAL_AUTOCHECKPOINT
from tribulnation.engine.manager.metrics_window import Win
from tribulnation.engine.metrics import Counter, Gauge, Histogram, registry

C = Counter('count', name='s.c')
G = Gauge('quote', name='s.g')
H = Histogram('s', name='s.h')
DEFS = {m.name: m.definition() for m in (C, G, H)}

T0 = 1_699_999_200.0  # a multiple of 10, 60 and 3600


class Clock:
  def __init__(self):
    self.now = T0

  def __call__(self) -> float:
    return self.now


def frame(*emits) -> list:
  registry.reset()
  registry.take()
  for fn in emits:
    fn()
  return registry.take()


@pytest_asyncio.fixture
async def sink(tmp_path):
  clock = Clock()
  store = MetricsStore(tmp_path / 'm.db', DaemonConfig.MetricsConfig(max_series=5))
  s = MetricsSink(store, resolve=DEFS.get, clock=clock)
  await s.open()
  s.worker.cancel()  # driven by hand
  yield s, clock
  await s.close()


@pytest.mark.asyncio
async def test_open_sets_wal_and_checkpoint_pragmas(tmp_path):
  store = MetricsStore(tmp_path / 'm.metrics.db')
  await store.open()
  try:
    values = []
    for name in (
      'journal_mode',
      'synchronous',
      'wal_autocheckpoint',
      'journal_size_limit',
    ):
      async with store.conn.execute(f'PRAGMA {name}') as cur:
        row = await cur.fetchone()
      assert row is not None
      values.append(row[0])
    assert values == ['wal', 1, WAL_AUTOCHECKPOINT, JOURNAL_SIZE_LIMIT]  # 1 is NORMAL
  finally:
    await store.close()


def test_metrics_path():
  assert metrics_path('/x/engine.db') == '/x/engine.metrics.db'
  assert metrics_path('sim.db') == 'sim.metrics.db'
  assert metrics_path(':memory:') == ':memory:'


@pytest.mark.asyncio
async def test_windows_close_rollup_and_prune(sink):
  s, clock = sink
  for i in range(60):  # 2 minutes of 2 s frames
    ts = T0 + 2 * (i + 1)
    clock.now = ts
    await s.ingest(
      'manager',
      ts,
      frame(
        lambda: C.of('p/a').inc(),
        lambda: G.of('p/a').set(i),
        lambda: H.of('p/a').observe(0.01),
      ),
    )
    await s.close_due(ts)
    await s.roll(ts)
  clock.now = T0 + 200
  await s.close_due(clock.now)
  await s.roll(clock.now)
  ids = {key[1]: sid for key, sid in s.store.ids.items()}
  tens = await s.store.points(10, T0, T0 + 200, [ids['s.c']])
  assert [ts for _, ts, _ in tens][:3] == [T0, T0 + 10, T0 + 20]
  assert sum(w.sum for *_, w in tens) == 60
  minutes = await s.store.points(60, T0, T0 + 200, [ids['s.c']])
  assert [(ts, w.sum) for _, ts, w in minutes][:2] == [(T0, 30.0), (T0 + 60, 30.0)]
  gauge = await s.store.points(60, T0, T0 + 60, [ids['s.g']])
  w = gauge[0][2]
  assert (w.min, w.max) == (0, 29) and w.last == 29
  hist = await s.store.points(60, T0, T0 + 60, [ids['s.h']])
  assert sum(hist[0][2].buckets.values()) == hist[0][2].n == 30
  live = s.live[ids['s.c']]
  assert live.spark and live.closed is not None
  # idempotent re-roll
  await s.store.reroll(T0 + 120)
  again = await s.store.points(60, T0, T0 + 200, [ids['s.c']])
  assert [(ts, w.sum) for _, ts, w in again][:2] == [(T0, 30.0), (T0 + 60, 30.0)]
  # prune past each tier's keep
  assert await s.store.prune(T0 + 3600 + 300) == []  # 1 min points remain
  assert await s.store.points(10, T0, T0 + 200) == []
  assert await s.store.points(60, T0, T0 + 200) != []
  # series without any point left are deleted, so max_series counts only those with data
  gone = await s.store.prune(T0 + 31 * 86400)
  assert sorted(gone) == sorted(ids.values())
  assert s.store.ids == {} and s.store.keys == {}


@pytest.mark.asyncio
async def test_series_pruned_frees_max_series(sink):
  s, clock = sink
  await s.ingest('manager', T0 + 2, frame(*[lambda i=i: G.of(f'p/{i}').set(1) for i in range(5)]))
  clock.now = T0 + 31 * 86400
  await s.close_due(clock.now)
  await s.prune(clock.now)
  assert s.store.ids == {} and s.live == {}
  await s.ingest('manager', clock.now, frame(lambda: G.of('p/new').set(1)))
  assert len(s.store.ids) == 1 and s.dropped == 0


@pytest.mark.asyncio
async def test_reroll_after_downtime_rolls_the_minutes_before_shutdown(tmp_path):
  clock = Clock()
  s = MetricsSink(MetricsStore(tmp_path / 'm.db'), resolve=DEFS.get, clock=clock)
  await s.open()
  s.worker.cancel()
  for i in range(45):  # 90 s of data, then shutdown at T0 + 90 without a roll
    ts = T0 + 2 * (i + 1)
    await s.ingest('manager', ts, frame(lambda: C.of('p/a').inc()))
  await s.close_due(float('inf'))
  await s.store.close()
  # restart 10 minutes later
  clock.now = T0 + 690
  again = MetricsSink(MetricsStore(tmp_path / 'm.db'), resolve=DEFS.get, clock=clock)
  await again.open()
  try:
    minutes = await again.store.points(60, T0, T0 + 700)
    assert [(ts, w.sum) for _, ts, w in minutes] == [(T0, 30.0), (T0 + 60, 15.0)]
    hours = await again.store.points(3600, T0, T0 + 700)
    assert [w.sum for *_, w in hours] == [45.0]
  finally:
    await again.close()


@pytest.mark.asyncio
async def test_close_rolls_the_current_buckets(tmp_path):
  clock = Clock()
  s = MetricsSink(MetricsStore(tmp_path / 'm.db'), resolve=DEFS.get, clock=clock)
  await s.open()
  s.worker.cancel()
  clock.now = T0 + 20
  await s.ingest('manager', T0 + 20, frame(lambda: C.of('p/a').inc()))
  path = s.store.path
  await s.close()
  store = MetricsStore(path)
  await store.open()
  try:
    assert [w.sum for *_, w in await store.points(60, T0, T0 + 60)] == [1.0]
  finally:
    await store.close()


@pytest.mark.asyncio
async def test_bounds_follow_each_series_range(sink):
  s, clock = sink
  old = Histogram('ratio', range=(0, 1), name='s.r')
  new = Histogram('ratio', range=(0, 10), name='s.r')
  s.resolve = lambda metric: new.definition() if metric == 's.r' else None
  await s.ingest('manager', T0 + 2, frame(lambda: old.of('p/a').observe(0.5), lambda: new.of('p/b').observe(5)))
  by_hash = {key[2]: key for key in s.store.ids}
  assert by_hash[old.def_hash][8] == '0.0,1.0'  # the range is part of the series key
  assert s.bounds(by_hash[old.def_hash]) == list(old.bounds)  # never the new def's bounds
  assert s.bounds(by_hash[new.def_hash]) == list(new.bounds)
  assert (await s.store.load_defs()).keys() == {('s.r', new.def_hash)}


@pytest.mark.asyncio
async def test_max_series_refuses_into_dropped(sink):
  s, clock = sink
  rows = frame(*[lambda i=i: G.of(f'p/{i}').set(1) for i in range(8)])
  await s.ingest('manager', T0 + 2, rows)
  assert len(s.store.ids) == 5
  assert s.dropped == 3


@pytest.mark.asyncio
async def test_max_series_evicts_series_idle_for_a_day(sink):
  s, clock = sink
  await s.ingest(
    'manager', T0 + 2, frame(*[lambda i=i: G.of(f'p/{i}').set(1) for i in range(5)])
  )
  await s.close_due(T0 + 30)
  await s.write_pending()
  old = s.store.ids[next(k for k in s.store.ids if k[3] == 'p/0')]
  clock.now = late = T0 + 86_400 + 60
  await s.ingest(
    'manager', late, frame(*[lambda i=i: G.of(f'p/{i}').set(2) for i in range(1, 5)])
  )
  await s.ingest('manager', late, frame(lambda: G.of('p/new').set(1)))
  assert s.dropped == 0 and old not in s.live
  assert {k[3] for k in s.store.ids} == {'p/1', 'p/2', 'p/3', 'p/4', 'p/new'}
  assert old not in s.store.ids.values()  # its points expire with their tiers


@pytest.mark.asyncio
async def test_max_series_after_restart_refuses_then_evicts(tmp_path, caplog):
  clock = Clock()
  config = DaemonConfig.MetricsConfig(max_series=1)

  async def opened() -> MetricsSink:
    s = MetricsSink(
      MetricsStore(tmp_path / 'm.db', config), resolve=DEFS.get, clock=clock
    )
    await s.open()
    assert s.worker is not None
    s.worker.cancel()
    return s

  s = await opened()
  await s.ingest('manager', T0 + 2, frame(lambda: G.of('p/a').set(1)))
  await s.close()
  clock.now = T0 + 3600
  s = await opened()  # p/a is known from its stored points only
  try:
    for _ in range(2):
      await s.ingest('manager', clock.now, frame(lambda: G.of('p/b').set(1)))
    assert s.dropped == 2 and [k[3] for k in s.store.ids] == ['p/a']
    assert sum('max_series' in r.getMessage() for r in caplog.records) == 1
    clock.now = T0 + 86_400 + 3 * 3600
    await s.ingest('manager', clock.now, frame(lambda: G.of('p/b').set(1)))
    assert s.dropped == 2 and [k[3] for k in s.store.ids] == ['p/b']
  finally:
    await s.close()


@pytest.mark.asyncio
async def test_history_skips_a_series_evicted_while_loading(sink, monkeypatch):
  from tribulnation.engine.manager.metrics_view import history

  s, clock = sink
  await s.ingest(
    'manager', T0 + 2, frame(*[lambda i=i: G.of(f'p/{i}').set(1) for i in range(5)])
  )
  await s.close_due(T0 + 30)
  await s.write_pending()
  victim = s.store.ids[next(k for k in s.store.ids if k[3] == 'p/0')]
  points = s.store.points

  async def evicting(*args):
    found = await points(*args)
    keep = set(s.store.keys) - {victim}
    assert await s.store.evict(T0 + 86_400, keep) == [victim]
    s.live.pop(victim, None)
    return found

  monkeypatch.setattr(s.store, 'points', evicting)
  clock.now = T0 + 60
  out = await history(s, 's.g', {}, T0, T0 + 60, clock.now)
  assert sorted(e['task'] for e in out['series']) == ['p/1', 'p/2', 'p/3', 'p/4']


@pytest.mark.asyncio
async def test_defs_are_stored_and_reload(tmp_path):
  store = MetricsStore(tmp_path / 'm.db')
  s = MetricsSink(store, resolve=DEFS.get, clock=Clock())
  await s.open()
  await s.ingest('manager', T0 + 2, frame(lambda: H.of('p/a').observe(0.1)))
  await s.close_due(T0 + 30)
  await s.close()
  again = MetricsSink(MetricsStore(tmp_path / 'm.db'), clock=lambda: T0 + 60)
  await again.open()
  try:
    assert again.defs['s.h']['kind'] == 'histogram'
    assert len(again.live) == 1  # reloaded the last 15 minutes
  finally:
    await again.close()


@pytest.mark.asyncio
async def test_receive_drops_when_queue_full(tmp_path):
  s = MetricsSink(MetricsStore(tmp_path / 'm.db'))
  s.queue = __import__('asyncio').Queue(1)
  s.receive('manager', T0, [()])
  s.receive('manager', T0, [(), ()])
  assert s.dropped == 2


@pytest.mark.asyncio
async def test_summary_counts_only_the_last_minute(sink):
  from tribulnation.engine.manager.metrics_view import summary

  s, clock = sink
  await s.ingest('manager', T0 + 2, frame(lambda: C.of('p/a').inc(), lambda: H.of('p/a').observe(0.1)))
  await s.close_due(T0 + 20)
  counter, hist = (s.live[s.store.ids[k]] for k in sorted(s.store.ids, key=lambda k: k[1]) if k[1] in ('s.c', 's.h'))
  assert summary(s, counter, T0 + 30)['value'] == pytest.approx(1 / 60)
  assert summary(s, hist, T0 + 30)['p99'] is not None
  later = T0 + 300  # quiet since: the rate drops to 0, the histogram falls back to the 15 min span
  assert summary(s, counter, later)['value'] == 0.0
  quiet = summary(s, hist, later)
  assert quiet['p99'] is not None and quiet['window'] == 15 * 60 and quiet['n'] == 1
  gone = summary(s, hist, T0 + 20 * 60)
  assert gone['value'] is None and gone['p99'] is None
  assert summary(s, counter, T0 + 20 * 60)['stale'] is True
  assert summary(s, counter, T0 + 20 * 60, alive=True)['stale'] is False  # its task runs: 0, not stale


@pytest.mark.asyncio
async def test_zero_once_a_minute_shows_flat_zero(sink):
  """A counter's 0 sent once a minute (a task's lifecycle zeros): the view shows 0 and a flat history."""
  from tribulnation.engine.manager.metrics_view import history, series_data

  s, clock = sink
  for i in range(1, 600):  # 20 minutes of 2 s flushes, a zero every 30th
    clock.now = T0 + 2 * i
    await s.ingest('manager', clock.now, frame(lambda: C.of('p/a').inc(0)) if i % 30 == 0 else [])
    await s.close_due(clock.now)
  now = clock.now
  [series] = await series_data(s, now, {'p/a'})
  assert series['value'] == 0.0 and series['stale'] is False
  assert len(series['spark']) >= 10  # a flat 0 sparkline, not "none"
  points = (await history(s, 's.c', {'task': 'p/a'}, now - 900, now, now))['series'][0]['points']
  assert len(points) >= 14 and all(p[3] == 0 for p in points)


@pytest.mark.asyncio
async def test_series_metadata_bands_staleness_and_cap(sink):
  """Per-series bands and every from the row, stale after 3 x every since set_at, capped per window."""
  from tribulnation.engine.manager.metrics_view import summary
  from tribulnation.engine.metrics import Bands, ManualClock, param

  s, clock = sink
  polled = Gauge(
    'ratio',
    name='s.p',
    labels=('market',),
    every=param('every', 1),
    cap=1,
    bands=Bands(on='last', warn=param('warn', 0.5), bad=param('bad', 0.8)),
  )
  s.resolve = lambda metric: polled.definition() if metric == 's.p' else None
  registry.clock = ManualClock(now_wall=T0)
  try:
    params = type('P', (), {'every': 2.0, 'warn': 0.1, 'bad': 0.2})()
    handle = polled.handle('p/a', polled.resolve(params))
    registry.reset()
    registry.take()
    handle.set(0.15, market='m')
    handle.set(0.3, market='other')  # past the cap of 1: dropped, the series flagged
    await s.ingest('manager', T0 + 2, registry.take())
  finally:
    registry.clock = __import__('tribulnation.engine.metrics', fromlist=['x']).SystemClock()
  [live] = [v for v in s.live.values() if v.key[1] == 's.p']
  assert live.meta == {'every': 2.0, 'warn': 0.1, 'bad': 0.2, 'set_at': T0}
  now = T0 + 3
  got = summary(s, live, now)
  assert (got['value'], got['band'], got['flag']) == (0.15, 'warn', 'capped')
  got = summary(s, live, T0 + 7)  # set 7 s ago, every 2 s
  assert got['flag'] == 'stale' and got['stale'] and got['value'] == 0.15
  await s.close_due(T0 + 60)
  assert s.store.meta[live.id]['warn'] == 0.1


@pytest.mark.asyncio
async def test_quantiles_past_the_range_are_clipped(sink):
  """Rule 2.4: a quantile in the over or under slot reads as the range edge, flagged for "≥ hi" / "≤ lo"."""
  from tribulnation.engine.manager.metrics_view import summary

  s, clock = sink
  edge = Histogram('bps', name='s.e', range=(-20, 40))
  s.resolve = lambda metric: edge.definition() if metric == 's.e' else None
  await s.ingest('manager', T0 + 2, frame(*[lambda: edge.of('p/a').observe(90)] * 9, lambda: edge.of('p/a').observe(-50)))
  [live] = [v for v in s.live.values() if v.key[1] == 's.e']
  got = summary(s, live, T0 + 3)
  assert got['p99'] == 40 and got['clip'] == {'p99': 'over'}


def win(n: int, value: float, last: float | None) -> Win:
  w = Win()
  w.add(n, value, value, value, last, None)
  return w


KEY = ('manager', 's.g', 'h', '', '', '', '', '', '', 'p')
OLD_POINTS = """CREATE TABLE metric_points (series INTEGER, tier INTEGER, ts INTEGER, n INTEGER,
  sum REAL, min REAL, max REAL, last REAL, buckets BLOB, PRIMARY KEY (series, tier, ts)) WITHOUT ROWID;
INSERT INTO metric_points VALUES (1, 10, 0, 1, 1, 1, 1, 1, NULL);"""
OLD_INDEX = 'CREATE INDEX metric_points_tier_ts ON metric_points (tier, ts)'


@pytest.mark.asyncio
async def test_older_layout_is_reset_and_a_rebuilt_index_dropped(tmp_path, caplog):
  path = tmp_path / 'm.db'
  # the series-first key: history reset, with a warning
  with sqlite3.connect(path) as db:
    db.executescript(OLD_POINTS)
  store = MetricsStore(path)
  with caplog.at_level(logging.WARNING):
    await store.open()
  assert 'older layout' in caplog.text and await store.points(10, 0, 10) == []
  sid = await store.series_id(KEY, 'gauge')
  await store.write(10, [(sid, 0, win(1, 1, 1))])
  await store.close()
  with sqlite3.connect(path) as db:  # what an older release does after a rollback
    db.execute(OLD_INDEX)
  caplog.clear()
  store = MetricsStore(path)
  await store.open()
  try:
    assert caplog.text == '' and len(await store.points(10, 0, 10, [sid])) == 1
    index = "SELECT count(*) FROM sqlite_master WHERE name='metric_points_tier_ts'"
    assert await store.scalar(index) == 0
  finally:
    await store.close()


@pytest.mark.asyncio
async def test_rollup_last_is_the_latest_live_window(tmp_path):
  store = MetricsStore(tmp_path / 'm.db')
  await store.open()
  try:
    sid = await store.series_id(KEY, 'gauge')
    windows = [(sid, 0, win(1, 1, 5)), (sid, 10, win(1, 2, 7)), (sid, 20, Win())]
    await store.write(10, windows)
    await store.rollup(10, 60, 0)
    [(_, _, w)] = await store.points(60, 0, 60)
    assert (w.n, w.sum, w.min, w.max, w.last) == (2, 3, 1, 2, 7)
  finally:
    await store.close()


@pytest.mark.asyncio
async def test_series_without_points_are_swept_hourly(tmp_path):
  store = MetricsStore(tmp_path / 'm.db')
  await store.open()
  try:
    a = await store.series_id(KEY, 'gauge')
    assert await store.prune(T0) == [a]
    b = await store.series_id(KEY[:-1] + ('q',), 'gauge')
    assert await store.prune(T0 + 60) == []  # swept less than an hour ago
    assert await store.prune(T0 + 3600) == [b]
  finally:
    await store.close()


@pytest.mark.asyncio
async def test_evicted_ids_are_never_reused(tmp_path):
  path = tmp_path / 'm.db'
  store = MetricsStore(path)
  await store.open()
  a = await store.series_id(KEY, 'gauge')
  await store.write(3600, [(a, 0, win(1, 1, 1))])
  assert await store.evict(T0, set()) == [a]
  await store.close()
  store = MetricsStore(path)
  await store.open()
  try:
    b = await store.series_id(KEY, 'gauge')
    assert b > a and await store.points(3600, 0, 3600, [b]) == []
    await store.prune(T0)  # the orphan point expires with its tier
    assert await store.scalar('SELECT COUNT(*) FROM metric_points') == 0
  finally:
    await store.close()
