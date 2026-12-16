"""RPC, State, Stream through handles; cleanup IPC; logs and attribution (docs: concepts/requirements.md#using-a-handle)."""

import asyncio
import logging

import pytest

from tribulnation.engine.process import (
  BaseParams,
  Overflow,
  Handle,
  Process,
  Stale,
  State,
  StopReason,
  Stream,
  Unavailable,
)
from tribulnation.engine.runtime import Key, LogEntry, Runtime
from tribulnation.engine.runtime.cells import LocalCell

from conftest import Until

pytestmark = pytest.mark.asyncio

events: list[str] = []
gate = asyncio.Event()


@pytest.fixture(autouse=True)
def reset():
  global gate
  events.clear()
  gate = asyncio.Event()


class Source(Process[BaseParams]):
  ready = State[bool](False)
  price = State[float](0.0)
  ticks = Stream[int]()

  @Process.derived
  def doubled(self) -> float:
    return self.price() * 2

  @Process.rpc
  async def slow(self) -> str:
    self.log.info('serving slow')
    await gate.wait()
    return 'done'

  @Process.rpc
  async def fast(self) -> str:
    return 'fast'

  async def run(self):
    self.ready.set(True)
    await asyncio.Event().wait()


class Sink(Process[BaseParams]):
  @Handle.require(Source, when=Source.ready)
  def source(self) -> str:
    return 'one'

  async def run(self):
    events.append('sink run')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'cleanup {reason}')
    try:
      events.append(await self.source.call(Source.fast))
    except Unavailable:
      events.append('unavailable')


async def source_attempt(runtime: Runtime):
  attempt = runtime.tasks[Key('source', 'one')].attempt
  assert attempt is not None
  return attempt


async def test_streams_deliver_in_order(runtime: Runtime, until: Until):
  received: list[int] = []

  class Listener(Sink):
    async def run(self):
      async with self.source.subscribe(Source.ticks, queue_size=10) as ticks:
        events.append('subscribed')
        async for tick in ticks:
          received.append(tick)

  await runtime.start(Listener, 'l')
  await until(lambda: 'subscribed' in events)
  source = await source_attempt(runtime)
  for i in range(3):
    source.publishers['ticks'].publish(i)
  await until(lambda: received == [0, 1, 2])


async def test_latest_overflow_keeps_newest(runtime: Runtime, until: Until):
  received: list[int] = []
  release = asyncio.Event()

  class Lagging(Sink):
    async def run(self):
      async with self.source.subscribe(
        Source.ticks, queue_size=1, overflow='latest'
      ) as ticks:
        events.append('subscribed')
        await release.wait()
        async for tick in ticks:
          received.append(tick)

  await runtime.start(Lagging, 'l')
  await until(lambda: 'subscribed' in events)
  source = await source_attempt(runtime)
  for i in range(5):
    source.publishers['ticks'].publish(i)
  release.set()
  await until(lambda: received == [4])


async def test_fail_overflow_raises_after_buffered_events(
  runtime: Runtime, until: Until
):
  received: list[object] = []
  release = asyncio.Event()

  class Strict(Sink):
    async def run(self):
      async with self.source.subscribe(Source.ticks, queue_size=2) as ticks:
        events.append('subscribed')
        await release.wait()
        try:
          async for tick in ticks:
            received.append(tick)
        except Overflow:
          received.append('overflow')

  await runtime.start(Strict, 's')
  await until(lambda: 'subscribed' in events)
  source = await source_attempt(runtime)
  for i in range(4):
    source.publishers['ticks'].publish(i)
  release.set()
  await until(lambda: received == [0, 1, 'overflow'])


async def test_state_reads_and_staleness(runtime: Runtime, until: Until):
  reads: list[object] = []

  class Reader(Sink):
    async def run(self):
      reads.append(self.source.get(Source.price))
      await asyncio.sleep(0.03)
      try:
        self.source.get(Source.price, max_age=0.01)
      except Stale:
        reads.append('stale')

  await runtime.start(Reader, 'r')
  await until(lambda: reads == [0.0, 'stale'])


async def test_rpc_timeout(runtime: Runtime, until: Until):
  class Caller(Sink):
    async def run(self):
      try:
        await self.source.call(Source.slow.with_timeout(0.02))
      except TimeoutError:
        events.append('timeout')

  await runtime.start(Caller, 'c')
  await until(lambda: 'timeout' in events)
  assert events[0] == 'timeout'


async def test_cleanup_ipc_follows_availability(runtime: Runtime, until: Until):
  await runtime.start(Sink, 's')
  await until(lambda: events == ['sink run'])
  await runtime.stop(Sink, 's')
  await until(lambda: 'fast' in events)
  assert events == ['sink run', 'cleanup requested', 'fast']

  events.clear()
  await runtime.start(Sink, 's')
  await until(lambda: events == ['sink run'])
  # Restarting the source doesn't stop the sink: it loses the source instead.
  await runtime.restart(Source, 'one')
  await until(lambda: 'unavailable' in events)
  assert events[:3] == ['sink run', 'cleanup dependency', 'unavailable']


async def test_loss_fails_a_pending_cleanup_rpc(runtime: Runtime, until: Until):
  class Draining(Sink):
    async def shutdown(self, reason: StopReason):
      try:
        await self.source.call(Source.slow)
      except Unavailable:
        events.append('unavailable')

  await runtime.start(Draining, 'd')
  await until(lambda: events == ['sink run'])
  stopping = asyncio.create_task(runtime.stop(Draining, 'd'))
  await until(lambda: runtime.tasks[Key('draining', 'd')].status == 'stopping')
  await asyncio.sleep(0.01)
  source = await source_attempt(runtime)
  source.cells['ready'].set(False)
  await stopping
  assert events == ['sink run', 'unavailable']


async def started_sink(runtime: Runtime, until: Until) -> Sink:
  """Start `sink/s` and wait until it runs."""
  await runtime.start(Sink, 's')
  await until(lambda: events == ['sink run'])
  attempt = runtime.tasks[Key('sink', 's')].attempt
  assert attempt is not None and isinstance(attempt.instance, Sink)
  return attempt.instance


async def test_watch_yields_the_current_value_then_every_update(
  runtime: Runtime, until: Until
):
  sink = await started_sink(runtime, until)
  source = await source_attempt(runtime)
  price = source.cells['price']
  assert isinstance(price, LocalCell)
  price.set(1.0)
  async with sink.source.watch(Source.price) as prices:
    assert await anext(prices) == 1.0
    price.set(2.0)
    assert await anext(prices) == 2.0
    price.set(2.0)  # an unchanged value is no update
    price.set(3.0)
    assert await anext(prices) == 3.0


async def test_watch_skips_to_the_latest_value(runtime: Runtime, until: Until):
  sink = await started_sink(runtime, until)
  source = await source_attempt(runtime)
  price = source.cells['price']
  assert isinstance(price, LocalCell)
  async with sink.source.watch(Source.price) as prices:
    for value in (1.0, 2.0, 3.0):
      price.set(value)
    assert await anext(prices) == 3.0  # the initial 0.0 and 1.0, 2.0 were replaced
    price.set(4.0)
    assert await anext(prices) == 4.0


async def test_watch_follows_derived_values(runtime: Runtime, until: Until):
  sink = await started_sink(runtime, until)
  source = await source_attempt(runtime)
  price = source.cells['price']
  assert isinstance(price, LocalCell)
  async with sink.source.watch(Source.doubled) as doubled:
    assert await anext(doubled) == 0.0
    price.set(1.5)
    assert await anext(doubled) == 3.0


async def test_watch_is_released_on_cancellation(runtime: Runtime, until: Until):
  watching = asyncio.Event()

  class Watcher(Sink):
    async def run(self):
      async with self.source.watch(Source.price) as prices:
        async for _ in prices:
          watching.set()

  await runtime.start(Watcher, 'w')
  await until(watching.is_set)
  source = await source_attempt(runtime)
  listeners = source.cells['price'].listeners
  assert len(listeners) == 2  # the runtime's and the watch's
  await runtime.stop(Watcher, 'w')
  attempt = runtime.tasks[Key('watcher', 'w')].attempt
  assert attempt is not None
  assert len(listeners) == 1
  assert all(not edge.watches for edge in attempt.edges.values())


async def test_loss_fails_a_cleanup_watch(runtime: Runtime, until: Until):
  class Draining(Sink):
    async def shutdown(self, reason: StopReason):
      try:
        async with self.source.watch(Source.ready) as ready:
          async for value in ready:
            events.append(f'ready {value}')
      except Unavailable:
        events.append('unavailable')

  await runtime.start(Draining, 'd')
  await until(lambda: events == ['sink run'])
  stopping = asyncio.create_task(runtime.stop(Draining, 'd'))
  await until(lambda: 'ready True' in events)
  source = await source_attempt(runtime)
  source.cells['ready'].set(False)
  await stopping
  # The update that broke `when` is not delivered.
  assert events == ['sink run', 'ready True', 'unavailable']
  assert len(source.cells['ready'].listeners) == 1


async def test_logs_are_attributed_to_the_emitting_attempt(
  runtime: Runtime, until: Until
):
  entries: list[LogEntry] = []
  runtime.events.log_handlers.append(entries.append)
  logger = logging.getLogger('test.ipc')

  class Logger(Sink):
    async def run(self):
      logger.warning('from sink')  # not an owned logger: the app's level applies
      await self.source.call(Source.slow.with_timeout(1))

  await runtime.start(Logger, 'l')
  await until(lambda: any(e.msg == 'serving slow' for e in entries))
  gate.set()
  mine = {
    (e.process, e.id, e.msg)
    for e in entries
    if e.logger != 'tribulnation.engine.runtime'
  }
  assert ('logger', 'l', 'from sink') in mine
  assert ('source', 'one', 'serving slow') in mine


async def test_tasks_are_attributed_to_the_calling_task(runtime: Runtime, until: Until):
  actions: list[str] = []
  runtime.events.control_handlers.append(lambda a: actions.append(str(a)))

  class Manager(Process[BaseParams]):
    async def run(self):
      await self.tasks.start(Source, 'two', BaseParams())
      info = self.tasks.get(Source, 'two')
      events.append(f'managed {info.status if info else None}')
      await self.tasks.stop(Source, 'two')

  await runtime.start(Manager, 'main')
  await until(lambda: 'stop source/two by manager/main' in actions)
  assert 'start source/two by manager/main' in actions
  assert events == ['managed starting']
