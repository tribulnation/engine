"""Optional requirements: not preconditions, loss without stopping, rebinding (docs: concepts/requirements.md#optional-requirements)."""

from typing_extensions import Any
import asyncio

import pytest

from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  RestartPolicy,
  State,
  StopReason,
  Stream,
  Unavailable,
)
from tribulnation.engine.runtime import Key, Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

events: list[str] = []
crash = asyncio.Event()
release = asyncio.Event()


@pytest.fixture(autouse=True)
def reset_events():
  global crash, release
  events.clear()
  crash = asyncio.Event()
  release = asyncio.Event()


class BookParams(BaseParams):
  depth: int = 1


class Book(Process[BookParams]):
  """Auto-startable shared service that crashes on demand."""

  Params = BookParams
  restart = RestartPolicy(on='error', delay=0.1)
  live = State[bool](False)
  attempt = State[int](0)
  ticks = Stream[int]()

  @Process.rpc
  async def slow(self) -> str:
    await release.wait()
    return 'done'

  async def run(self):
    self.attempt.set(len([e for e in events if e == 'book run']) + 1)
    events.append('book run')
    self.live.set(True)
    await crash.wait()
    crash.clear()
    raise RuntimeError('feed died')


class ReaderParams(BaseParams):
  market: str = 'btc'


class Reader(Process[ReaderParams]):
  """Optionally requires the book; never stops because of it."""

  Params = ReaderParams

  @Handle.require(Book, when=Book.live, optional=True)
  def book(self) -> str:
    return self.params.market

  async def run(self):
    events.append('reader run')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'reader shutdown {reason}')


class NeedsParams(BaseParams):
  venue: str


class Unstartable(Process[NeedsParams]):
  """Can't be auto-started: its params have no defaults."""

  Params = NeedsParams

  async def run(self):
    await asyncio.Event().wait()


class Tolerant(Process[ReaderParams]):
  """Optionally requires a task that can't be auto-started."""

  Params = ReaderParams

  @Handle.require(Unstartable, optional=True)
  def missing(self) -> str:
    return self.params.market

  async def run(self):
    events.append('tolerant run')
    await asyncio.Event().wait()


def instance(runtime: Runtime, name: str, id: str) -> Any:
  """The current process instance of a task."""
  attempt = runtime.tasks[Key(name, id)].attempt
  assert attempt is not None
  return attempt.instance


def status(runtime: Runtime, name: str, id: str) -> str | None:
  task = runtime.tasks.get(Key(name, id))
  return None if task is None else task.status


async def start_reader(runtime: Runtime, until: Until) -> Any:
  """Start `reader/btc` and wait until its book is available."""
  await runtime.start(Reader, 'btc', ReaderParams())
  await until(lambda: status(runtime, 'reader', 'btc') == 'running')
  reader = instance(runtime, 'reader', 'btc')
  await until(lambda: reader.book.available)
  return reader


async def test_auto_started_and_available(runtime: Runtime, until: Until):
  reader = await start_reader(runtime, until)
  assert status(runtime, 'book', 'btc') == 'running'
  assert reader.book.get(Book.attempt) == 1


async def test_unmet_optional_target_is_not_a_precondition(
  runtime: Runtime, until: Until
):
  await runtime.start(Tolerant, 'btc', ReaderParams())
  await until(lambda: status(runtime, 'tolerant', 'btc') == 'running')
  tolerant = instance(runtime, 'tolerant', 'btc')
  assert not tolerant.missing.available
  assert tolerant.missing.status == 'stopped'
  with pytest.raises(Unavailable):
    tolerant.missing.get(Book.live)
  assert events == ['tolerant run']


async def test_target_crash_does_not_stop_the_dependent(runtime: Runtime, until: Until):
  reader = await start_reader(runtime, until)
  crash.set()
  await until(lambda: not reader.book.available)
  assert status(runtime, 'reader', 'btc') == 'running'
  with pytest.raises(Unavailable):
    reader.book.get(Book.attempt)
  await until(lambda: reader.book.available)
  assert reader.book.get(Book.attempt) == 2  # rebound to the new attempt
  assert instance(runtime, 'reader', 'btc') is reader
  assert 'reader shutdown dependency' not in events


async def test_when_false_makes_it_unavailable_without_stopping(
  runtime: Runtime, until: Until
):
  reader = await start_reader(runtime, until)
  book = runtime.tasks[Key('book', 'btc')].attempt
  assert book is not None
  book.cells['live'].set(False)
  await until(lambda: not reader.book.available)
  assert status(runtime, 'reader', 'btc') == 'running'
  book.cells['live'].set(True)
  await until(lambda: reader.book.available)
  assert reader.book.get(Book.attempt) == 1


async def test_pending_call_fails_with_unavailable_on_loss(
  runtime: Runtime, until: Until
):
  reader = await start_reader(runtime, until)
  call = asyncio.create_task(reader.book.call(Book.slow))
  await asyncio.sleep(0.02)
  crash.set()
  with pytest.raises(Unavailable):
    await call
  assert status(runtime, 'reader', 'btc') == 'running'
  await until(lambda: reader.book.available)
  release.set()
  assert await reader.book.call(Book.slow) == 'done'


async def test_target_is_kept_while_needed_then_auto_stopped(
  runtime: Runtime, until: Until
):
  await start_reader(runtime, until)
  await asyncio.sleep(0.2)
  assert status(runtime, 'book', 'btc') == 'running'
  await runtime.stop(Reader, 'btc')
  await until(lambda: status(runtime, 'book', 'btc') == 'stopped')


async def test_explicit_stop_of_target_does_not_stop_the_dependent(
  runtime: Runtime, until: Until
):
  reader = await start_reader(runtime, until)
  await runtime.stop(Book, 'btc')
  await until(lambda: not reader.book.available)
  assert status(runtime, 'book', 'btc') == 'stopped'
  assert status(runtime, 'reader', 'btc') == 'running'
  assert instance(runtime, 'reader', 'btc') is reader


async def test_subscription_fails_on_loss_and_resubscribes(
  runtime: Runtime, until: Until
):
  reader = await start_reader(runtime, until)

  def publish(value: int):
    book = runtime.tasks[Key('book', 'btc')].attempt
    assert book is not None
    book.publishers['ticks'].publish(value)

  async with reader.book.subscribe(Book.ticks) as ticks:
    publish(1)
    assert await anext(ticks) == 1
    crash.set()
    with pytest.raises(Unavailable):
      await anext(ticks)
  await until(lambda: reader.book.available)
  async with reader.book.subscribe(Book.ticks) as ticks:
    publish(2)
    assert await anext(ticks) == 2


async def test_watch_follows_the_target_to_its_new_attempt(
  runtime: Runtime, until: Until
):
  reader = await start_reader(runtime, until)
  async with reader.book.watch(Book.attempt) as attempts:
    assert await anext(attempts) == 1
    crash.set()
    assert await anext(attempts) == 2  # the restarted attempt's current value


async def test_watch_waits_while_the_target_is_unavailable(
  runtime: Runtime, until: Until
):
  reader = await start_reader(runtime, until)
  book = runtime.tasks[Key('book', 'btc')].attempt
  assert book is not None
  book.cells['live'].set(False)
  assert not reader.book.available
  async with reader.book.watch(Book.attempt) as attempts:
    value = asyncio.create_task(anext(attempts))
    await asyncio.sleep(0.1)
    assert not value.done()
    book.cells['live'].set(True)
    assert await value == 1
  assert len(book.cells['attempt'].listeners) == 1  # nothing leaked


async def test_watch_waits_again_if_the_target_is_lost_before_it_resumes(
  runtime: Runtime, until: Until
):
  reader = await start_reader(runtime, until)
  book = runtime.tasks[Key('book', 'btc')].attempt
  assert book is not None
  book.cells['live'].set(False)
  async with reader.book.watch(Book.attempt) as attempts:
    value = asyncio.create_task(anext(attempts))
    await asyncio.sleep(0.05)
    # Available, then lost again before the waiting watch resumes.
    book.cells['live'].set(True)
    book.cells['live'].set(False)
    await asyncio.sleep(0.05)
    assert not value.done()
    crash.set()
    assert await value == 2  # the restarted attempt's, not the lost one's
  assert len(book.cells['attempt'].listeners) == 1  # nothing left on the lost one
