"""The registry: accumulator math, label rules, drops, swap, flusher, buckets and the emit microbenchmark."""

import asyncio
import math
import time

import pytest

from tribulnation.engine.metrics import Counter, Gauge, Histogram, ManualClock, registry
from tribulnation.engine.metrics import buckets
from tribulnation.engine.metrics.decl import MAX_LABEL_SETS, WIDE_LABEL_SETS
from tribulnation.engine.metrics.registry import MAX_KEYS, Flusher

C = Counter('count', name='t.c')
G = Gauge('quote', name='t.g', labels=('account',))
H = Histogram('s', name='t.h')
L = Histogram('bps', name='t.l', range=(-10, 50))


@pytest.fixture(autouse=True)
def clean():
  registry.reset()
  registry.take()
  yield
  registry.reset()
  registry.clock = __import__(
    'tribulnation.engine.metrics', fromlist=['x']
  ).SystemClock()


def rows() -> dict[tuple[str, str, str], tuple]:
  return {(r[0], r[1], r[3]): r for r in registry.take()}


def test_counter_gauge_histogram_math():
  clock = registry.clock = ManualClock()
  c = C.of('p/a')
  c.inc()
  c.inc(4)
  g = G.of('p/a')
  for v in (3, 1, 7, 2):
    g.set(v, account='x')
    clock.advance(1)
  h = H.of('p/a')
  for v in (0.001, 0.002, 0.004):
    h.observe(v)
  got = rows()
  assert got[('p/a', 't.c', '')][7:9] == (2, 5.0)
  n, total, lo, hi, last = got[('p/a', 't.g', 'x')][7:12]
  assert (n, total, lo, hi, last) == (4, 13.0, 1.0, 7.0, 2.0)  # 1 s at each value
  hist = got[('p/a', 't.h', '')]
  assert hist[7] == 3 and math.isclose(hist[8], 0.007)
  assert sum(n for _, n in hist[12]) == 3
  [carried] = registry.take()  # swapped: only the gauge repeats, at its last value
  assert carried[1] == 't.g' and carried[7:12] == (0, 0.0, 2.0, 2.0, 2.0)


def test_gauges_are_time_weighted_and_repeat_until_the_attempt_ends():
  clock = registry.clock = ManualClock()
  g = G.of('p/a')
  g.set(10, account='x')
  clock.advance(3)
  g.set(0, account='x')
  clock.advance(1)
  [row] = registry.take()
  n, total, lo, hi, last = row[7:12]
  assert (n, total, lo, hi, last) == (4, 30.0, 0.0, 10.0, 0.0)  # mean 7.5, not 5
  assert row[15]['set_at'] == clock.now_wall - 1
  clock.advance(2)
  [again] = registry.take()
  assert again[7:12] == (2, 0.0, 0.0, 0.0, 0.0) and again[15]['set_at'] == row[15]['set_at']
  clock.advance(1)
  registry.end('p/a')
  clock.advance(5)
  [final] = registry.take()
  assert final[7] == 1  # closed at the end, not at the take
  assert registry.take() == []


def test_label_set_cap_flags_the_series():
  g = Gauge('count', name='t.capped', labels=('market',), cap=2)
  for m in ('a', 'b', 'c'):
    g.of('p/a').set(1, market=m)
  rows = [r for r in registry.take() if r[1] == 't.capped']
  assert len(rows) == 2 and all(r[15]['capped'] for r in rows)
  rows = [r for r in registry.take() if r[1] == 't.capped']
  assert all('capped' not in r[15] for r in rows)  # per window


def test_labels_wrong_keys_nan_and_cap_go_to_dropped():
  g = G.of('p/a')
  g.set(1)  # missing account
  g.set(1, account='x', market='m')
  g.set(float('nan'), account='x')
  g.set(float('inf'), account='x')
  g.set('nope', account='x')  # type: ignore[arg-type]
  for i in range(MAX_LABEL_SETS + 3):
    g.set(i, account=str(i))
  got = rows()
  assert got[('', 'metrics.dropped', '')][8] == 8
  assert len([k for k in got if k[1] == 't.g']) == MAX_LABEL_SETS
  wide = Counter('count', name='t.wide', labels=('market',), cap=WIDE_LABEL_SETS)
  for i in range(MAX_LABEL_SETS + 3):
    wide.of('p/a').inc(market=str(i))
  assert len([r for r in registry.take() if r[1] == 't.wide']) == MAX_LABEL_SETS + 3


def test_quote_unit_carries_its_currency():
  q = Counter('quote', name='t.q', labels=('market',))
  q.of('p/a').inc(5, market='m', quote='USDT')
  q.of('p/a').inc(1, market='n')
  rows = {r[5]: r for r in registry.take() if r[1] == 't.q'}
  assert rows['m'][15] == {'quote': 'USDT'} and rows['m'][8] == 5
  assert rows['n'][15] is None


def test_bound_and_unattributed():
  bound = C.of('p/a').bind()
  for _ in range(3):
    bound.inc()
  C.of(None).inc()
  got = rows()
  assert got[('p/a', 't.c', '')][8] == 3
  assert got[('', 'metrics.dropped', '')][8] == 1


def test_disabled_registry_is_a_no_op():
  registry.enabled = False
  try:
    C.of('p/a').inc()
    assert registry.take() == []
  finally:
    registry.enabled = True


def test_time_and_since_use_the_metrics_clock():
  clock = registry.clock = ManualClock()
  h = H.of('p/a')
  with h.time():
    clock.advance(0.25)
  t0 = clock.mono()
  clock.advance(0.5)
  h.since(t0)
  hist = rows()[('p/a', 't.h', '')]
  assert (hist[9], hist[10]) == (0.25, 0.5)


def test_linear_buckets_under_and_over():
  h = L.of('p/a')
  for v in (-50, -10, 0, 49, 51):
    h.observe(v)
  pairs = dict(rows()[('p/a', 't.l', '')][12])
  assert pairs[0] == 2  # -50 and -10 (<= lo)
  assert pairs[61] == 1  # 51 (> hi)
  assert L.slots == 62


def test_quantiles_merge_and_blob_roundtrip():
  bounds = buckets.log_bounds()
  values = [0.001 * (i + 1) for i in range(100)]
  counts = [0] * (len(bounds) + 1)
  from bisect import bisect_left

  for v in values:
    counts[bisect_left(bounds, v)] += 1
  p50 = buckets.quantile(counts, bounds, 0.5, min(values), max(values))
  p99 = buckets.quantile(counts, bounds, 0.99, min(values), max(values))
  assert p50 is not None and 0.05 <= p50 <= 0.05 * 1.25
  assert p99 is not None and 0.099 <= p99 <= 0.1
  merged: dict[int, int] = {}
  buckets.merge(merged, buckets.sparse(counts))
  buckets.merge(merged, buckets.sparse(counts))
  assert sum(merged.values()) == 200
  blob = buckets.pack(sorted(merged.items()))
  assert buckets.unpack(blob) == tuple(sorted(merged.items()))
  assert buckets.quantile([0] * 3, bounds, 0.5, 0, 1) is None


@pytest.mark.asyncio
async def test_flusher_sends_rows_and_final_flush():
  sent = []
  async with Flusher(lambda ts, r: sent.append((ts, r)), interval=0.01):
    C.of('p/a').inc()
    await asyncio.sleep(0.05)
    C.of('p/a').inc()
  assert sum(row[8] for _, frame in sent for row in frame) == 2


@pytest.mark.asyncio
async def test_flusher_skips_when_not_ready():
  sent = []
  ready = False
  flusher = Flusher(lambda ts, r: sent.append(r), interval=0.01, ready=lambda: ready)
  async with flusher:
    C.of('p/a').inc()
    await asyncio.sleep(0.04)
    assert sent == []
    ready = True
    await asyncio.sleep(0.04)
  assert sum(row[8] for frame in sent for row in frame) == 1


def test_emit_microbenchmark():
  """Rule 6.1: < 2 µs per bound counter inc and histogram observe."""
  counter = C.of('p/a').bind()
  hist = H.of('p/a').bind()
  labelled = G.of('p/a')
  n = 100_000

  def per_call(fn) -> float:
    best = math.inf
    for _ in range(3):
      start = time.perf_counter()
      for _ in range(n):
        fn()
      best = min(best, (time.perf_counter() - start) / n)
    return best

  inc = per_call(counter.inc)
  observe = per_call(lambda: hist.observe(0.0123))
  labelled_set = per_call(lambda: labelled.set(1.0, account='x'))
  print(
    f'inc {inc * 1e6:.2f} µs, observe {observe * 1e6:.2f} µs, labelled set {labelled_set * 1e6:.2f} µs'
  )
  assert inc < 2e-6
  assert observe < 2e-6


def test_label_set_cap_holds_across_flushes_until_the_attempt_ends():
  """Rule 2.7: 64 label sets per metric per attempt, not per flush window."""
  c = Counter('count', name='t.churn', labels=('market',), cap=3)
  for flush in range(3):
    for i in range(3):
      c.of('p/a').inc(market=f'm{flush}-{i}')
    registry.take()
  rows = []
  for i in range(3):
    c.of('p/a').inc(market=f'late{i}')
  rows = [r for r in registry.take() if r[1] == 't.churn']
  assert rows == []
  registry.end('p/a')
  c.of('p/a').inc(market='next-attempt')
  assert [r[5] for r in registry.take() if r[1] == 't.churn'] == ['next-attempt']


def test_an_unhashable_label_value_is_a_drop_not_an_error():
  """Rule 2.7: emit never raises."""
  from typing_extensions import Literal

  g = Gauge('bool', name='t.unhash', extra=('reason', Literal['a', 'other']))
  g.of('p/a').set(1, reason=['x'])  # type: ignore[arg-type]
  g.of('p/a').bind(reason={'x': 1})  # type: ignore[arg-type]
  rows = registry.take()
  assert not [r for r in rows if r[1] == 't.unhash']
  assert any(r[1] == 'metrics.dropped' for r in rows)


def test_a_row_that_fails_at_take_is_dropped_not_the_flush():
  """A label whose `str()` raises loses its own row, not the other accumulators or the carried gauges."""

  class Bad:
    def __hash__(self):
      return 1

    def __str__(self):
      raise RuntimeError('no str')

  g = Gauge('count', name='t.badstr', labels=('account',))
  g.of('p/a').set(1, account=Bad())  # type: ignore[arg-type]
  g.of('p/a').set(2, account='ok')
  C.of('p/a').inc()
  got = rows()
  assert ('p/a', 't.badstr', 'ok') in got and ('p/a', 't.c', '') in got
  assert not [k for k in got if k[1] == 't.badstr' and k[2] != 'ok']
  again = rows()  # the bad gauge isn't carried; the good one is, with the drop
  assert ('p/a', 't.badstr', 'ok') in again
  assert again[('', 'metrics.dropped', '')][8] == 1


def test_process_key_cap_goes_to_dropped():
  registry.max_keys = 3
  try:
    wide = Counter('count', name='t.keys', labels=('market',), cap=WIDE_LABEL_SETS)
    for i in range(5):
      wide.of('p/a').inc(market=str(i))
    got = registry.take()
    assert len([r for r in got if r[1] == 't.keys']) == 3
    assert [r[8] for r in got if r[1] == 'metrics.dropped'] == [2]
  finally:
    registry.max_keys = MAX_KEYS
