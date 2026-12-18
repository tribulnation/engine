"""Built-in task metrics: loop and handler time, inbox depth and overflows, lifecycle from TaskInfo, process probes."""

from typing_extensions import Any, cast
from datetime import datetime, timezone
import asyncio

import pytest

from tribulnation.engine.diagnostics import Instrumentation
from tribulnation.engine.manager.metrics_tasks import ZERO_EVERY, TaskMetrics
from tribulnation.engine.metrics import registry
from tribulnation.engine.process import BaseParams, Handle, Process, Stream, TaskInfo
from tribulnation.engine.runtime import Runtime


class Source(Process[BaseParams], name='m-source'):
  events = Stream[int]()

  @Process.loop(every=0.005)
  async def burst(self):
    for i in range(20):
      self.events.publish(i)


class Slow(Process[BaseParams], name='m-slow'):
  @Handle.require(Source, reads=[Source.events])
  def source(self) -> str:
    return 'a'

  @Process.on(source, Source.events, queue_size=10)
  async def on_event(self, event: int):
    await asyncio.sleep(0.002)


def by_metric(rows: list) -> dict[tuple[str, str], tuple]:
  merged: dict[tuple[str, str], tuple] = {}
  for row in rows:
    merged[(row[0], row[1])] = row
  return merged


@pytest.mark.asyncio
async def test_loop_handler_inbox_metrics():
  registry.reset()
  registry.take()
  async with Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05) as rt:
    await rt.start(Slow, 'b', BaseParams())
    await asyncio.sleep(0.3)
  rows = by_metric(registry.take())
  assert rows[('m-source/a', 'task.loop_time')][7] > 0
  assert rows[('m-slow/b', 'task.handler_time')][7] > 0
  assert rows[('m-slow/b', 'task.inbox_depth')][10] >= 0  # sampled per flush: see the next test
  assert rows[('m-slow/b', 'task.inbox_overflows')][8] >= 1


def test_inbox_depth_is_sampled_and_falls_back_to_zero():
  """`task.inbox_depth` is the deepest open inbox of the task at each flush, not the depth at the last push."""
  from tribulnation.engine.metrics.builtin import TASK_INBOX_DEPTH
  from tribulnation.engine.runtime.streams import LocalInbox, _inboxes

  registry.reset()
  inbox = LocalInbox[int].open(10, 'fail')
  inbox.task = 'm-q/a'
  _inboxes[id(inbox)] = inbox
  TASK_INBOX_DEPTH.of('m-q/a').set(0)
  for i in range(3):
    inbox.push(i)
  depth = lambda: by_metric(registry.take())[('m-q/a', 'task.inbox_depth')][11]
  assert depth() == 3
  while not inbox.queue.empty():
    inbox.queue.get_nowait()
  assert depth() == 0
  registry.end('m-q/a')
  registry.take()
  inbox.push(1)
  assert ('m-q/a', 'task.inbox_depth') not in by_metric(registry.take())  # never after the attempt ended


def info(status: str, attempt: int, error: str | None = None) -> TaskInfo[Any]:
  return TaskInfo(
    process='p',
    id='a',
    params=BaseParams(),
    status=cast(Any, status),
    attempt=attempt,
    stop_reason=None,
    error=error,
    traceback=None,
    started_at=datetime.now(timezone.utc),
    stopped_at=None,
  )


def test_lifecycle_up_restarts_errors():
  registry.reset()
  registry.take()
  tm = TaskMetrics()
  # The supervisor's order: `starting` with the failed attempt's number, then the next.
  for snapshot in (
    info('starting', 0),
    info('starting', 1),
    info('running', 1),
    info('starting', 1, 'RuntimeError: x'),
    info('starting', 2, 'RuntimeError: x'),
    info('running', 2, 'RuntimeError: x'),
    info('error', 2, 'RuntimeError: y'),
  ):
    tm.changed(snapshot, 1)
  rows = by_metric(registry.take())
  assert rows[('p/a', 'task.restarts')][8] == 1
  assert rows[('p/a', 'task.errors')][8] == 2
  assert rows[('p/a', 'task.up')][11] == 0  # last
  assert tm.up == {}
  tm.changed(info('running', 1), 2)
  tm.collect()
  rows = by_metric(registry.take())
  assert rows[('p/a', 'task.up')][11] == 1
  # A start right after the stop is a restart (API restart, sim kill); a late one isn't.
  assert rows[('p/a', 'task.restarts')][8] == 1
  tm.changed(info('stopped', 1), 2)
  tm.ended['p/a'] -= 60
  tm.changed(info('running', 1), 3)
  assert by_metric(registry.take())[('p/a', 'task.restarts')][8] == 0  # a real 0


def test_lifecycle_zeros_at_start_then_once_a_minute():
  """An idle task's flush carries `task.up` only; its lifecycle zeros go out at the start, then once a minute."""
  registry.reset()
  registry.take()
  tm = TaskMetrics()
  tm.changed(info('running', 1), 1)
  tm.collect()
  assert len(by_metric(registry.take())) == 5  # task.up and four zeros
  tm.collect()
  assert set(by_metric(registry.take())) == {('p/a', 'task.up')}
  tm.zeroed['p/a'] -= ZERO_EVERY + 1  # a minute on
  tm.collect()
  assert len(by_metric(registry.take())) == 5


def test_stale_errors_count_once():
  """A clean or dependency-ended attempt, then one failure: the stale error on later statuses doesn't count again."""
  registry.reset()
  registry.take()
  tm = TaskMetrics()
  for snapshot in (
    info('running', 1),
    info('waiting', 2),
    info('running', 2),
    info('starting', 2, 'RuntimeError: x'),
    info('starting', 3, 'RuntimeError: x'),
    info('waiting', 3, 'RuntimeError: x'),
    info('running', 3, 'RuntimeError: x'),
  ):
    tm.changed(snapshot, 1)
  assert by_metric(registry.take())[('p/a', 'task.errors')][8] == 1


@pytest.mark.asyncio
async def test_instrumentation_feeds_process_metrics():
  registry.reset()
  registry.take()
  async with Instrumentation(interval=60, lag_interval=0.01):
    await asyncio.sleep(0.1)
    rows = by_metric(registry.take())
  assert rows[('', 'proc.loop_lag')][7] >= 3
  assert rows[('', 'proc.rss')][11] > 0
  assert ('', 'proc.cpu') in rows
  assert not any('Instrumentation' in repr(c) for c in registry.collectors)


def test_coordinator_passes_worker_frames_on():
  from types import SimpleNamespace

  from tribulnation.engine.workers import Coordinator

  coordinator = Coordinator(1, '/tmp/unused-metrics-test.sock', cast(Any, ['true']))
  got = []
  coordinator.metrics_handlers.append(lambda *frame: got.append(frame))
  coordinator.received(
    cast(Any, SimpleNamespace(index=3)), ('metrics', 12.0, [('row',)])
  )
  assert got == [('w3', 12.0, [('row',)])]
