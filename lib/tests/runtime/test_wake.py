"""Waking a loop on dependencies' State updates or a timer with `wake_on` (docs: concepts/requirements.md#using-a-handle)."""

from typing_extensions import Any, AsyncGenerator, AsyncIterator, cast
from itertools import pairwise
import asyncio

import pytest

from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  RestartPolicy,
  State,
  Unavailable,
  wake_on,
)
from tribulnation.engine.process import wake
from tribulnation.engine.runtime import Key, Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

crashes: dict[str, asyncio.Event] = {}
"""Set to crash the book of one market."""


@pytest.fixture(autouse=True)
def reset(monkeypatch: pytest.MonkeyPatch):
  crashes.clear()
  pending.clear()
  monkeypatch.setattr(wake, 'AVAILABILITY_POLL', 0.01)


class Book(Process[BaseParams], name='wake-book'):
  """One market's book; crashes on demand and restarts."""

  restart = RestartPolicy(on='error', delay=0.05)
  live = State[bool](False)
  price = State[int](0)

  async def run(self):
    self.live.set(True)
    crash = crashes.setdefault(self.id, asyncio.Event())
    await crash.wait()
    crash.clear()
    raise RuntimeError('feed died')


class Positions(Process[BaseParams], name='wake-positions'):
  """Account positions."""

  size = State[int](0)

  async def run(self):
    await asyncio.Event().wait()


class QuoterParams(BaseParams):
  markets: list[str]


class Quoter(Process[QuoterParams], name='wake-quoter'):
  """Hard-requires positions and one book per market."""

  @Handle.require(Positions)
  def positions(self) -> str:
    return 'main'

  @Handle.require_all(Book, when=Book.live)
  def books(self) -> set[str]:
    return set(self.params.markets)

  async def run(self):
    await asyncio.Event().wait()


class Lenient(Process[QuoterParams], name='wake-lenient'):
  """Optionally requires one book per market."""

  @Handle.require_all(Book, when=Book.live, optional=True)
  def books(self) -> set[str]:
    return set(self.params.markets)

  async def run(self):
    await asyncio.Event().wait()


async def started(runtime: Runtime, until: Until, process: type[Process[Any]]) -> Any:
  """Start `process` as `q` and return its instance once running."""
  await runtime.start(process, 'q', QuoterParams(markets=['btc', 'eth']))
  await until(lambda: runtime.tasks[Key(process.name, 'q')].status == 'running')
  attempt = runtime.tasks[Key(process.name, 'q')].attempt
  assert attempt is not None
  return attempt.instance


def cell(runtime: Runtime, name: str, id: str, state: str) -> Any:
  """A State cell of a task's current attempt."""
  attempt = runtime.tasks[Key(name, id)].attempt
  assert attempt is not None
  return attempt.cells[state]


async def woke(wakes: AsyncIterator[None], timeout: float = 0.1) -> bool:
  """Whether the iterator yields within `timeout` seconds."""
  try:
    await asyncio.wait_for(asyncio.shield(anext_task(wakes)), timeout)
  except TimeoutError:
    return False
  else:
    return True


pending: dict[int, 'asyncio.Task[None]'] = {}
"""The in-flight `anext` of each iterator, kept across timeouts."""


def anext_task(wakes: AsyncIterator[None]) -> 'asyncio.Task[None]':
  """The iterator's in-flight `anext`, started if none is."""
  task = pending.get(id(wakes))
  if task is None or task.done():
    task = pending[id(wakes)] = asyncio.ensure_future(anext(wakes))
  return task


async def close(wakes: AsyncIterator[None]):
  """Cancel any in-flight `anext` of the iterator, then close it."""
  if (task := pending.pop(id(wakes), None)) is not None:
    task.cancel()
    await asyncio.wait([task])
  await cast(AsyncGenerator[None, None], wakes).aclose()


def followers() -> list[str]:
  """Names of the live `wake_on` follower tasks."""
  return [
    t.get_name() for t in asyncio.all_tasks() if t.get_name().startswith('wake_on')
  ]


async def test_yields_immediately_then_waits(runtime: Runtime, until: Until):
  quoter = await started(runtime, until, Quoter)
  wakes = wake_on((quoter.positions, Positions.size), (quoter.books, Book.price))
  assert await woke(wakes)
  assert sorted(followers()) == [
    'wake_on btc.price',
    'wake_on eth.price',
    'wake_on main.size',
  ]
  assert not await woke(wakes)
  await close(wakes)


async def test_wakes_on_one_handle_of_a_require_all(runtime: Runtime, until: Until):
  quoter = await started(runtime, until, Quoter)
  wakes = wake_on((quoter.positions, Positions.size), (quoter.books, Book.price))
  assert await woke(wakes)
  cell(runtime, 'wake-book', 'eth', 'price').set(5)
  assert await woke(wakes)
  cell(runtime, 'wake-positions', 'main', 'size').set(1)
  assert await woke(wakes)
  assert not await woke(wakes)
  await close(wakes)


async def test_bursts_collapse_into_one_wake_up(runtime: Runtime, until: Until):
  quoter = await started(runtime, until, Quoter)
  wakes = wake_on((quoter.books, Book.price))
  assert await woke(wakes)
  for price in range(1, 6):
    cell(runtime, 'wake-book', 'btc', 'price').set(price)
    cell(runtime, 'wake-book', 'eth', 'price').set(price)
    await asyncio.sleep(0)
  assert await woke(wakes)
  assert not await woke(wakes)
  await close(wakes)


async def test_timer_wakes_without_updates(runtime: Runtime, until: Until):
  quoter = await started(runtime, until, Quoter)
  loop = asyncio.get_running_loop()
  times: list[float] = []
  async for _ in wake_on((quoter.books, Book.price), every=0.05):
    times.append(loop.time())
    if len(times) == 3:
      break
  assert all(b - a >= 0.045 for a, b in pairwise(times))
  await until(lambda: not followers())  # leaving the loop closes it


async def test_optional_target_lost_and_back_keeps_the_loop(
  runtime: Runtime, until: Until
):
  lenient = await started(runtime, until, Lenient)
  wakes = wake_on((lenient.books, Book.price))
  assert await woke(wakes)
  crashes['eth'].set()
  assert await woke(wakes, 1)  # the loss wakes it
  assert sorted(followers()) == [
    'wake_on btc.price',
    'wake_on eth.price',
  ]  # still watching
  await until(lambda: lenient.books['eth'].available)
  assert await woke(wakes, 1)  # so does the return, through the same watch
  assert sorted(followers()) == ['wake_on btc.price', 'wake_on eth.price']
  cell(runtime, 'wake-book', 'eth', 'price').set(7)
  assert await woke(wakes)
  await close(wakes)


async def test_hard_target_lost_raises_unavailable(runtime: Runtime, until: Until):
  quoter = await started(runtime, until, Quoter)
  wakes = wake_on((quoter.books, Book.price))
  assert await woke(wakes)
  crashes.setdefault('btc', asyncio.Event()).set()
  with pytest.raises(Unavailable):
    await asyncio.wait_for(anext_task(wakes), 1)
  assert not followers()


async def test_cancelling_the_loop_leaves_no_tasks(runtime: Runtime, until: Until):
  quoter = await started(runtime, until, Quoter)
  woken = asyncio.Event()

  async def loop():
    async for _ in wake_on(
      (quoter.positions, Positions.size), (quoter.books, Book.price)
    ):
      woken.set()

  task = asyncio.create_task(loop())
  await asyncio.wait_for(woken.wait(), 1)
  assert len(followers()) == 3
  task.cancel()
  with pytest.raises(asyncio.CancelledError):
    await task
  assert not followers()
  assert len(cell(runtime, 'wake-book', 'btc', 'price').listeners) == 1  # the runtime's


async def test_an_external_wake_event_wakes_the_loop(runtime: Runtime, until: Until):
  quoter = await started(runtime, until, Quoter)
  event = asyncio.Event()
  wakes = wake_on((quoter.books, Book.price), wake=event)
  assert await woke(wakes)
  assert not await woke(wakes)
  event.set()
  assert await woke(wakes)
  assert not event.is_set() and not await woke(wakes)
  await close(wakes)


async def test_a_timer_alone_needs_no_sources():
  loop = asyncio.get_running_loop()
  times: list[float] = []
  async for _ in wake_on(every=0.03):
    times.append(loop.time())
    if len(times) == 3:
      break
  assert all(b - a >= 0.025 for a, b in pairwise(times))
