"""Metrics API: definitions with live series, history by tier, and a 2 s live feed."""

from typing_extensions import TYPE_CHECKING, Annotated, Any
from contextvars import Context
import asyncio
import contextlib
import logging
import time

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from tribulnation.engine.metrics.builtin import BUILTINS, group_of
from tribulnation.engine.metrics.std import STD

from .metrics_sink import MetricsSink
from .metrics_tasks import attribute_doc
from .metrics_reasons import coverage, no_data_reason, uncovered
from .metrics_view import MAX_POINTS, SeriesCache, badge, history, window_data

if TYPE_CHECKING:
  from .manager import Manager

log = logging.getLogger(__name__)

WS_INTERVAL = 2.0
WS_QUEUE = 8


def metrics_router(manager: 'Manager') -> APIRouter:
  """`/metrics`, `/metrics/badge`, `/metrics/history` and `/metrics/ws`, under the API prefix."""
  router = APIRouter(prefix='/metrics')
  cache = SeriesCache(ttl=WS_INTERVAL)
  queues: set[asyncio.Queue[dict[str, Any]]] = set()
  feed: list[asyncio.Task[None]] = []

  def sink() -> MetricsSink | None:
    return manager.metrics.sink

  def definitions() -> list[dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    # A class marked `metrics_prototype = True` (a local demo patch) declares or feeds
    # prototype metrics: the page badges them.
    proto = {
      cls.__name__
      for cls in manager.processes.values()
      if getattr(cls, 'metrics_prototype', False) is True
    }
    for metric in BUILTINS:
      found[metric.id] = {**metric.definition(), 'group': group_of(metric)}
    for metric in STD:
      found[metric.id] = {
        **metric.definition(),
        'group': 'std',
        'prototype': metric.feeder in proto,
      }
    for process in manager.processes.values():
      for metric in process.members.metrics.values():
        found.setdefault(
          metric.id,
          {
            **metric.definition(doc=attribute_doc(metric)),
            'group': 'plugin',
            'prototype': process.__name__ in proto,
          },
        )
    current = sink()
    for id, data in ({} if current is None else current.defs).items():
      found.setdefault(id, {**data, 'group': 'plugin', 'unloaded': True})
    return list(found.values())

  def running_tasks() -> list[tuple[str, str, Any]]:
    """`(class name, id, params)` of every active task: std feeders and their coverage."""
    try:
      processes = manager.processes
      return [
        (processes[info.process].__name__, info.id, info.params)
        for info in manager.active()
        if info.process in processes
      ]
    except Exception:
      return []

  def running_keys() -> set[str] | None:
    """Task keys of the active tasks; None when unknown."""
    try:
      return {f'{info.process}/{info.id}' for info in manager.active()}
    except Exception:
      return None

  def state() -> str:
    config = manager.metrics.config
    current = sink()
    if not config.enabled:
      return 'disabled'
    if current is None:
      return 'unavailable'
    return 'failed' if current.failed else 'ok'

  @router.get('')
  async def get_metrics() -> dict[str, Any]:
    # async: it reads the sink on the loop that mutates it, never from a thread.
    now = time.time()
    current = sink()
    defs = definitions()
    series: list[dict[str, Any]] = []
    if current is not None:
      now, series = await cache.get(current, running_keys())
    seen = {s['metric'] for s in series}
    stored = (
      set() if current is None else {key[1] for key, _ in current.store.keys.values()}
    )
    workers = hasattr(manager.runtime, 'metrics_handlers')
    tasks = running_tasks()
    running = {cls for cls, _, _ in tasks}
    covered = coverage(tasks)
    accounts = {s['account'] for s in series if s['account']}
    markets = {
      s['market'] for s in series if s['market'] and s['metric'].startswith('venue.')
    }
    for data in defs:
      data['no_data'] = (
        None
        if data['id'] in seen
        else no_data_reason(
          data,
          state=state(),
          workers=workers,
          running=running,
          stored=data['id'] in stored,
        )
      )
      data.update(uncovered(data, covered, accounts, markets))
    return {
      'now': now,
      'step': None if current is None else current.step,
      'state': state(),
      'hosts': sorted({s['host'] for s in series}),
      'defs': defs,
      'series': series,
    }

  @router.get('/badge')
  async def get_badge() -> dict[str, Any]:
    """Series counts by band, for the dashboard's nav badge while the Metrics page is closed."""
    current = sink()
    if current is None:
      return {'state': state(), 'series': 0, 'bad': 0, 'warn': 0, 'stale': 0}
    _, series = await cache.get(current, running_keys())
    return {'state': state(), **badge(series)}

  @router.get('/history')
  async def get_history(
    metric: str,
    task: str | None = None,
    account: str | None = None,
    venue: str | None = None,
    market: str | None = None,
    host: str | None = None,
    process: str | None = None,
    id: int | None = None,
    start: Annotated[float | None, Query(alias='from')] = None,
    end: Annotated[float | None, Query(alias='to')] = None,
    points: int = MAX_POINTS,
  ) -> dict[str, Any]:
    now = time.time()
    end = now if end is None else end
    start = end - 3600 if start is None else start
    filters = {
      'host': host,
      'process': process,
      'task': task,
      'account': account,
      'venue': venue,
      'market': market,
    }
    current = sink()
    if current is None:
      return {'metric': metric, 'from': start, 'to': end, 'tier': None, 'series': []}
    return await history(
      current, metric, filters, start, end, now, max(points, 1), series_id=id
    )

  async def broadcast():
    while queues:
      await asyncio.sleep(WS_INTERVAL)
      try:
        await send_windows()
      except Exception:
        log.exception('metrics live feed: a frame failed; still running')

  async def send_windows():
    current = sink()
    if current is None:
      return
    message = {'t': 'metrics', 'now': time.time(), 'step': current.step}
    message['windows'] = await window_data(current, message['now'], running_keys())
    for queue in list(queues):
      if queue.full():
        queue.get_nowait()  # drop the oldest, never close the socket
      queue.put_nowait(message)

  @router.websocket('/ws')
  async def metrics_ws(ws: WebSocket):
    await ws.accept()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(WS_QUEUE)
    queues.add(queue)
    if not feed or feed[0].done():
      feed[:] = [asyncio.create_task(broadcast(), name='metrics:ws', context=Context())]
    closed = asyncio.ensure_future(drain(ws))
    try:
      while not closed.done():
        get = asyncio.ensure_future(queue.get())
        await asyncio.wait({get, closed}, return_when=asyncio.FIRST_COMPLETED)
        if not get.done():
          get.cancel()
          break
        await ws.send_json(get.result())
    except (WebSocketDisconnect, RuntimeError):
      pass
    finally:
      queues.discard(queue)
      closed.cancel()
      with contextlib.suppress(Exception):
        await ws.close()

  return router


async def drain(ws: WebSocket):
  """Read (and ignore) client messages until the socket closes."""
  with contextlib.suppress(WebSocketDisconnect, RuntimeError):
    while True:
      await ws.receive_text()
