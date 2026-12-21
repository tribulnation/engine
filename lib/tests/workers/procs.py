"""Processes the worker tests run: defined at the top level, so worker processes import them."""

import asyncio
import os

from tribulnation.engine import (
  BaseParams,
  Handle,
  Process,
  RestartPolicy,
  State,
  StopReason,
  Stream,
  Unavailable,
)


class Source(Process[BaseParams]):
  """Exposes every kind of member, and where it runs."""

  ready = State[bool](False)
  price = State[float](0.0)
  ticks = Stream[int]()

  @Process.derived
  def doubled(self) -> float:
    return self.price() * 2

  @Process.rpc
  async def pid(self) -> int:
    return os.getpid()

  @Process.rpc
  async def set_price(self, price: float):
    self.price.set(price)

  @Process.rpc
  async def tick(self, n: int):
    self.ticks.publish(n)

  @Process.rpc
  async def fail(self):
    raise ValueError('boom')

  @Process.rpc
  async def unready(self):
    self.ready.set(False)

  @Process.rpc
  async def hang(self):
    await asyncio.Event().wait()

  async def run(self):
    self.ready.set(True)
    await asyncio.Event().wait()


class Near(Process[BaseParams]):
  """Colocates its own Source."""

  pid = State[int](0)
  source_pid = State[int](0)

  @Handle.require(Source, when=Source.ready, colocate=True)
  def source(self) -> str:
    return self.id

  async def run(self):
    self.pid.set(os.getpid())
    self.source_pid.set(await self.source.call(Source.pid))
    await asyncio.Event().wait()


class Beside(Near, name='beside'):
  """Colocates the same Source as the Near of its id, under another name."""


class Bridge(Process[BaseParams]):
  """Colocates two Sources, `a` and `b`."""

  @Handle.require(Source, when=Source.ready, colocate=True)
  def a(self) -> str:
    return 'a'

  @Handle.require(Source, when=Source.ready, colocate=True)
  def b(self) -> str:
    return 'b'

  async def run(self):
    await asyncio.Event().wait()


class Far(Process[BaseParams]):
  """Uses the shared Source without colocating, through every kind of IPC."""

  pid = State[int](0)
  source_pid = State[int](0)
  doubled = State[float](0.0)
  ticks = State[list[int]]([])
  error = State[str]('')
  cleanup = State[str]('')
  loop = State[str]('')
  """Package of the event loop's class: `asyncio` or `uvloop`"""

  @Handle.require(Source, when=Source.ready)
  def source(self) -> str:
    return 'shared'

  async def run(self):
    self.pid.set(os.getpid())
    self.loop.set(type(asyncio.get_running_loop()).__module__.partition('.')[0])
    self.source_pid.set(await self.source.call(Source.pid))
    await self.source.call(Source.set_price, 3.0)
    self.doubled.set(self.source.get(Source.doubled))
    try:
      await self.source.call(Source.fail)
    except ValueError as exc:
      self.error.set(str(exc))
    async with self.source.subscribe(Source.ticks) as ticks:
      for n in range(3):
        await self.source.call(Source.tick, n)
      received: list[int] = []
      async for tick in ticks:
        received.append(tick)
        if len(received) == 3:
          break
      self.ticks.set(received)
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    self.log.info('cleanup %s', reason)


class Spawner(Process[BaseParams]):
  """Starts and stops tasks through `self.tasks`, from a worker."""

  started = State[str]('')

  async def run(self):
    info = await self.tasks.start(Source, 'spawned', BaseParams())
    self.started.set(info.status)
    await asyncio.Event().wait()


class Follower(Process[BaseParams]):
  """Follows the shared Source optionally, recording its availability and watching its price."""

  seen = State[list[str]]([])
  prices = State[list[float]]([])

  @Handle.require(Source, when=Source.ready, optional=True)
  def source(self) -> str:
    return 'shared'

  async def run(self):
    while True:
      state = 'available' if self.source.available else 'unavailable'
      if not self.seen() or self.seen()[-1] != state:
        self.seen.set([*self.seen(), state])
      if state == 'available':
        try:
          async with self.source.watch(Source.price) as prices:
            async for price in prices:
              self.prices.set([*self.prices(), price])
        except Unavailable:
          pass
      await asyncio.sleep(0.01)


class KeyedParams(BaseParams):
  market: str = 'a'


class Keyed(Process[KeyedParams]):
  """Keyed by its market."""

  def task_id(self) -> str | None:
    return self.params.market

  async def run(self):
    await asyncio.Event().wait()


class Announcer(Process[BaseParams]):
  """Publishes on a shown and a hidden Stream, including an event that can't be pickled."""

  fills = Stream[object](ui=True)
  book = Stream[int]()

  async def run(self):
    for n in range(3):
      self.fills.publish(n)
      self.book.publish(n)
    self.fills.publish(lambda: None)
    await asyncio.Event().wait()


class Tally(Process[BaseParams]):
  """Counts its attempts in a durable State, failing until the count reaches 3."""

  restart = RestartPolicy(on='error', delay=0.01)
  count = State[int](0, durable=True)

  async def run(self):
    self.count.set(self.count() + 1)
    if self.count() < 3:
      raise RuntimeError('again')
    await asyncio.Event().wait()
