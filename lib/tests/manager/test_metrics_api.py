"""Metrics API shapes over a real manager and a temp metrics store: /api/metrics, history and the ws."""

from collections.abc import AsyncIterator
from typing_extensions import Any, cast
import asyncio

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager import metrics_api
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.metrics import (
  Bands,
  Counter,
  Explain,
  Gauge,
  Histogram,
  diagram,
  registry,
)
from tribulnation.engine.process import BaseParams, Process
from tribulnation.engine.runtime import Runtime


class Emitter(Process[BaseParams], name='emitter'):
  """Emits a plug-in counter and histogram, and runs a loop."""

  ticks = Counter('count')
  """Loop ticks."""

  edge = Histogram(
    'bps',
    labels=('market',),
    range=(-20, 40),
    explain=Explain(example=3.3, diagram=diagram.distance(a='quote', b='hedge')),
    bands=Bands(on='p50', warn=2, bad=0, worse='lower'),
  )
  """Edge per quote."""

  quoting = Gauge('bool')
  """1 while quoting."""

  @Process.loop(every=0.01)
  async def tick(self):
    self.ticks.inc()
    self.quoting.set(1)
    self.edge.observe(5.0, market='BTC')
    self.log.warning('tick')


Fixture = tuple[Manager, AsyncClient]


@pytest_asyncio.fixture
async def api(tmp_path) -> AsyncIterator[Fixture]:
  registry.reset()
  registry.take()
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  async with Manager(runtime, Store(tmp_path / 'engine.db')).register(
    Emitter
  ) as manager:
    assert (tmp_path / 'engine.metrics.db').exists()
    transport = ASGITransport(app=manager_api(manager))
    async with AsyncClient(transport=transport, base_url='http://test') as client:
      yield manager, client


async def pump(manager: Manager, *, seconds: float = 0.2):
  """Run tasks a while, then flush the registry into the sink and close its windows."""
  await asyncio.sleep(seconds)
  await manager.recorder.flush()
  sink = manager.metrics.sink
  assert sink is not None and manager.metrics.flusher is not None
  manager.metrics.flusher.flush()
  while not sink.queue.empty():
    await sink.ingest(*sink.queue.get_nowait())
  await sink.close_due(sink.clock() + 60)
  manager.metrics.flusher.flush()
  while not sink.queue.empty():
    await sink.ingest(*sink.queue.get_nowait())


@pytest.mark.asyncio
async def test_metrics_defs_series_and_history(api: Fixture):
  manager, client = api
  await manager.start('emitter', 'a')
  await pump(manager)

  body = (await client.get('/api/metrics')).json()
  assert set(body) == {'now', 'step', 'state', 'hosts', 'defs', 'series'}
  assert body['state'] == 'ok' and body['step'] == 10
  defs = {d['id']: d for d in body['defs']}
  edge = defs['emitter:edge']
  assert edge['group'] == 'plugin' and edge['owner'] == 'emitter'
  assert edge['explain']['text'] == 'Edge per quote.'
  assert edge['no_data'] is None
  assert defs['proc.loop_lag']['group'] == 'engine'
  assert defs['worker.rpc']['no_data'].startswith('single process')
  assert defs['venue.write_rtt']['no_data'] is not None
  assert defs['fills']['group'] == 'std'
  assert defs['task.up']['explain']['diagram']['template'] == 'level'

  series = {(s['metric'], s['task']): s for s in body['series']}
  assert series[('task.up', 'emitter/a')]['value'] == 1
  assert series[('task.up', 'emitter/a')]['band'] == 'ok'
  assert series[('emitter:ticks', 'emitter/a')]['value'] > 0
  assert series[('task.log_warnings', 'emitter/a')]['value'] > 0
  loop = series[('task.loop_time', 'emitter/a')]
  assert loop['p99'] is not None and loop['spark']
  edge_series = series[('emitter:edge', 'emitter/a')]
  assert edge_series['market'] == 'BTC' and edge_series['stat'] == 'p50'
  assert edge_series['band'] == 'ok'
  # An unbanded bool gauge shows its time-weighted mean (share of time), not its last value.
  quoting = series[('emitter:quoting', 'emitter/a')]
  assert quoting['stat'] == 'mean' and quoting['value'] == 1

  history = (
    await client.get(
      '/api/metrics/history', params={'metric': 'emitter:edge', 'task': 'emitter/a'}
    )
  ).json()
  assert history['tier'] == 10 and history['kind'] == 'histogram'
  assert len(history['bounds']) == 61
  [one] = history['series']
  assert one['market'] == 'BTC'
  ts, n, mean, lo, hi, last, p50, p90, p99 = one['points'][0]
  assert n > 0 and mean == 5.0 and p50 is not None
  assert sum(one['buckets']) == sum(p[1] for p in one['points'])

  # `id` pins one series where null labels would match them all.
  up = series[('task.up', 'emitter/a')]
  for sid, want in ((one['id'], []), (up['id'], [up['id']])):
    pinned = (
      await client.get('/api/metrics/history', params={'metric': 'task.up', 'id': sid})
    ).json()
    assert [s['id'] for s in pinned['series']] == want

  wide = (
    await client.get(
      '/api/metrics/history',
      params={
        'metric': 'emitter:ticks',
        'from': body['now'] - 7 * 86400,
        'to': body['now'],
      },
    )
  ).json()
  assert wide['tier'] == 3600


@pytest.mark.asyncio
async def test_disabled_metrics(tmp_path):
  from tribulnation.engine.config import EngineConfig

  config = EngineConfig.model_validate({'daemon': {'metrics': {'enabled': False}}})
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  try:
    async with Manager(runtime, Store(tmp_path / 'e.db'), config) as manager:
      transport = ASGITransport(app=manager_api(manager))
      async with AsyncClient(transport=transport, base_url='http://test') as client:
        body = (await client.get('/api/metrics')).json()
    assert body['state'] == 'disabled' and body['series'] == []
    assert body['defs'][0]['no_data'].startswith('metrics are disabled')
    assert not (tmp_path / 'e.metrics.db').exists()
  finally:
    registry.enabled = True


def test_metrics_websocket(tmp_path, monkeypatch):
  from starlette.testclient import TestClient

  monkeypatch.setattr(metrics_api, 'WS_INTERVAL', 0.05)
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  manager = Manager(runtime, Store(tmp_path / 'engine.db')).register(Emitter)
  with TestClient(manager_api(manager)) as client:
    portal = client.portal
    assert portal is not None
    portal.call(manager.__aenter__)
    try:
      portal.call(manager.start, 'emitter', 'w')
      portal.call(pump, manager)
      with client.websocket_connect('/api/metrics/ws') as ws:
        message = ws.receive_json()
    finally:
      portal.call(manager.__aexit__, None, None, None)
  assert message['t'] == 'metrics' and message['step'] == 10
  window = message['windows'][0]
  assert set(window) == {
    'id',
    'open',
    'closed',
    'value',
    'stat',
    'p99',
    'clip',
    'band',
    'flag',
    'stale',
  }
  closed = next(w['closed'] for w in message['windows'] if w['closed'])
  assert len(closed) == 9


@pytest.mark.asyncio
async def test_badge_counts_without_series(api: Fixture):
  manager, client = api
  await manager.start('emitter', 'a')
  await pump(manager)
  body = (await client.get('/api/metrics/badge')).json()
  assert set(body) == {'state', 'series', 'bad', 'warn', 'stale'}
  assert body['state'] == 'ok' and body['series'] > 0


@pytest.mark.asyncio
async def test_series_cache_shares_one_pass_per_ttl(monkeypatch):
  from tribulnation.engine.manager import metrics_view

  calls: list[float] = []

  async def fake(sink: Any, now: float, running: Any = None) -> list[dict[str, Any]]:
    calls.append(now)
    await asyncio.sleep(0.01)
    return [{'band': 'bad', 'stale': False}]

  monkeypatch.setattr(metrics_view, 'series_data', fake)
  clock = [100.0]
  cache = metrics_view.SeriesCache(ttl=2.0, clock=lambda: clock[0])
  sink = cast(Any, object())
  got = await asyncio.gather(*(cache.get(sink) for _ in range(5)))
  assert len(calls) == 1 and all(g == got[0] for g in got)
  clock[0] += 1.0
  await cache.get(sink)
  assert len(calls) == 1
  clock[0] += 1.5
  await cache.get(sink)
  assert len(calls) == 2
  assert metrics_view.badge(got[0][1]) == {'series': 1, 'bad': 1, 'warn': 0, 'stale': 0}


def test_metrics_websocket_survives_a_failing_frame(tmp_path, monkeypatch):
  from starlette.testclient import TestClient

  monkeypatch.setattr(metrics_api, 'WS_INTERVAL', 0.05)
  real = metrics_api.window_data
  failed: list[bool] = []

  async def flaky(*args: Any, **kwargs: Any):
    if not failed:
      failed.append(True)
      raise RuntimeError('boom')
    return await real(*args, **kwargs)

  monkeypatch.setattr(metrics_api, 'window_data', flaky)
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  manager = Manager(runtime, Store(tmp_path / 'engine.db')).register(Emitter)
  with TestClient(manager_api(manager)) as client:
    portal = client.portal
    assert portal is not None
    portal.call(manager.__aenter__)
    try:
      with client.websocket_connect('/api/metrics/ws') as ws:
        message = ws.receive_json()
    finally:
      portal.call(manager.__aexit__, None, None, None)
  assert failed and message['t'] == 'metrics'
