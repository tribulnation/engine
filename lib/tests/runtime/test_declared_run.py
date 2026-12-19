"""The default `run()` of declared loops and handlers (docs: concepts/processes.md#loops-and-handlers)."""

from typing_extensions import Any
from itertools import pairwise
import asyncio
import time

import pytest

from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Overflow,
  Process,
  RestartPolicy,
  State,
  StopReason,
  Stream,
  loops,
  wake,
)
from tribulnation.engine.runtime import Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

seen: dict[str, list[Any]] = {}
"""What the bodies saw, by name."""
instances: dict[str, Any] = {}
"""Each attempt's instance, by task key."""
crashes: set[str] = set()
"""Task keys of feeds whose next `idle` run raises."""


def record(name: str, value: Any):
  """Append to `seen[name]`."""
  seen.setdefault(name, []).append(value)


@pytest.fixture(autouse=True)
def reset(monkeypatch: pytest.MonkeyPatch):
  seen.clear()
  instances.clear()
  crashes.clear()
  monkeypatch.setattr(wake, 'AVAILABILITY_POLL', 0.01)
  monkeypatch.setattr(loops, 'RESUBSCRIBE_DELAY', 0.01)


class FeedParams(BaseParams):
  """Params of `Feed`."""

  name: str = 'a'
  """The task id."""


class Feed(Process[FeedParams], name='decl-feed'):
  """A scripted target: tests set its States and publish its events."""

  restart = RestartPolicy(on='error', delay=0.05)
  live = State[bool](True)
  value = State[int](0)
  ticks = Stream[int]()

  def task_id(self) -> str | None:
    """The `name` param."""
    return self.params.name

  async def setup(self):
    """Register the instance."""
    instances[self.task_key] = self

  @Process.rpc
  async def emit(self, tick: int) -> None:
    """Publish a tick."""
    self.ticks.publish(tick)

  @Process.loop()
  async def idle(self):
    """Raise when woken with its key in `crashes`."""
    if self.task_key in crashes:
      crashes.discard(self.task_key)
      raise RuntimeError('feed crashed')


class WatcherParams(BaseParams):
  """Params of `Watcher`."""

  main: str = 'a'
  others: list[str] = []
  every: float = 0.05
  pause: float = 0.0


class Watcher(Process[WatcherParams], name='decl-watcher'):
  """Follows one feed and, optionally, several more."""

  @Handle.require(
    Feed, calls=[Feed.emit], reads=[Feed.value, Feed.ticks], when=Feed.live
  )
  def feed(self) -> tuple[str, FeedParams]:
    """The main feed."""
    return self.params.main, FeedParams(name=self.params.main)

  @Handle.require_all(Feed, reads=[Feed.value], optional=True)
  def more(self) -> dict[str, FeedParams]:
    """The optional feeds."""
    return {o: FeedParams(name=o) for o in self.params.others}

  runs = State[int](0)

  async def setup(self):
    """Register the instance."""
    instances[self.task_key] = self
    record('setup', time.monotonic())

  @Process.loop(every=lambda self: self.params.every)
  async def timed(self):
    """Record the run's start."""
    record('timed', time.monotonic())
    self.runs.set(self.runs() + 1)
    await asyncio.sleep(self.params.pause)

  @Process.loop(wake_on=[(feed, Feed.value)])
  async def woken(self):
    """Record the feed's value."""
    record('woken', self.feed.get(Feed.value))

  @Process.loop()
  async def bare(self):
    """Record the run."""
    record('bare', time.monotonic())
    await asyncio.sleep(self.params.pause)

  @Process.loop(wake_on=[(more, Feed.value)])
  async def others(self):
    """Record the available feeds' values."""
    record(
      'others', {id: h.get(Feed.value) for id, h in self.more.items() if h.available}
    )

  @Process.on(feed, Feed.value)
  async def on_value(self, value: int):
    """Record the value."""
    record('on_value', value)
    await asyncio.sleep(self.params.pause)

  @Process.on(feed, Feed.ticks, queue_size=10)
  async def on_ticks(self, tick: int):
    """Record the event."""
    record('on_ticks', tick)

  @Process.on(more, Feed.value)
  async def on_more(self, id: str, value: int):
    """Record the entry and the value."""
    record('on_more', (id, value))


async def start_watcher(runtime: Runtime, until: Until, **params: Any) -> Watcher:
  """Start a watcher and wait for its first runs."""
  await runtime.start(Watcher, 'w', WatcherParams(**params))
  await until(
    lambda: 'decl-watcher/w' in instances and 'bare' in seen and 'on_value' in seen
  )
  return instances['decl-watcher/w']


async def test_setup_runs_before_the_loops(runtime: Runtime, until: Until):
  await start_watcher(runtime, until)
  assert seen['setup'][0] <= min(seen['bare'][0], seen['timed'][0])


async def test_every_counts_from_the_end_of_a_run(runtime: Runtime, until: Until):
  await start_watcher(runtime, until, every=0.06, pause=0.03)
  await until(lambda: len(seen.get('timed', [])) >= 5)
  gaps = [b - a for a, b in pairwise(seen['timed'])]
  assert all(0.085 <= gap < 0.15 for gap in gaps), gaps


async def test_a_body_slower_than_every_still_pauses_every(
  runtime: Runtime, until: Until
):
  await start_watcher(runtime, until, every=0.04, pause=0.05)
  await until(lambda: len(seen.get('timed', [])) >= 4)
  gaps = [b - a for a, b in pairwise(seen['timed'])]
  assert all(0.085 <= gap < 0.15 for gap in gaps), gaps


@pytest.mark.parametrize('every', [float('inf'), 0.0])
async def test_an_every_value_that_is_not_finite_and_positive_ends_the_attempt(
  runtime: Runtime, until: Until, every: float
):
  await runtime.start(Watcher, 'w', WatcherParams(every=every))
  await until(
    lambda: (i := runtime.get(Watcher, 'w')) is not None and i.error is not None
  )
  info = runtime.get(Watcher, 'w')
  assert info is not None and info.error == (
    f'ValueError: Watcher.timed: every gave {every!r}; it must be a finite number '
    'greater than 0'
  )
  assert 'setup' in seen and 'timed' not in seen and 'bare' not in seen


async def test_a_bare_loop_runs_once_then_on_wake(runtime: Runtime, until: Until):
  watcher = await start_watcher(runtime, until)
  await asyncio.sleep(0.1)
  assert len(seen['bare']) == 1
  watcher.bare.wake()
  await until(lambda: len(seen['bare']) == 2)


async def test_wakes_during_a_run_collapse_into_one(runtime: Runtime, until: Until):
  watcher = await start_watcher(runtime, until, pause=0.1)
  watcher.bare.wake()
  await until(lambda: len(seen['bare']) == 2)
  for _ in range(3):
    watcher.bare.wake()
  await asyncio.sleep(0.35)
  assert len(seen['bare']) == 3


async def test_run_once_refuses_a_running_loop(runtime: Runtime, until: Until):
  watcher = await start_watcher(runtime, until)
  with pytest.raises(RuntimeError, match='Watcher.bare is running in this attempt'):
    await watcher.bare.run_once()


async def test_run_once_runs_the_body_outside_an_attempt():
  watcher = Watcher.__new__(Watcher)
  object.__setattr__(watcher, 'params', WatcherParams())
  await watcher.bare.run_once()
  await watcher.bare.run_once()
  assert len(seen['bare']) == 2


async def test_wake_on_a_source_reruns_the_loop(runtime: Runtime, until: Until):
  await start_watcher(runtime, until)
  instances['decl-feed/a'].value.set(7)
  await until(lambda: seen['woken'][-1] == 7)
  assert seen['woken'][0] == 0


async def test_wake_on_a_require_all_follows_every_entry(
  runtime: Runtime, until: Until
):
  await start_watcher(runtime, until, others=['b', 'c'])
  await until(lambda: seen.get('others', [{}])[-1] == {'b': 0, 'c': 0})
  instances['decl-feed/c'].value.set(4)
  await until(lambda: seen['others'][-1] == {'b': 0, 'c': 4})
  crashes.add('decl-feed/b')
  instances['decl-feed/b'].idle.wake()
  await until(lambda: 'b' not in seen['others'][-1])
  await until(lambda: seen['others'][-1] == {'b': 0, 'c': 4})


async def test_on_a_state_gets_the_current_then_the_latest_value(
  runtime: Runtime, until: Until
):
  await start_watcher(runtime, until, pause=0.05)
  feed = instances['decl-feed/a']
  for value in range(1, 6):
    feed.value.set(value)
  await until(lambda: seen['on_value'][-1] == 5)
  assert seen['on_value'][0] == 0
  assert len(seen['on_value']) < 6


async def test_on_a_stream_gets_every_event_in_order(runtime: Runtime, until: Until):
  await start_watcher(runtime, until)
  feed = instances['decl-feed/a']
  for tick in range(8):
    feed.ticks.publish(tick)
  await until(lambda: len(seen.get('on_ticks', [])) == 8)
  assert seen['on_ticks'] == list(range(8))


async def test_handlers_run_per_entry_and_follow_optional_targets(
  runtime: Runtime, until: Until
):
  await start_watcher(runtime, until, others=['b', 'c'])
  await until(lambda: {'b', 'c'} <= {id for id, _ in seen.get('on_more', [])})
  crashed = instances['decl-feed/c']
  crashes.add('decl-feed/c')
  crashed.idle.wake()
  instances['decl-feed/b'].value.set(3)
  await until(lambda: ('b', 3) in seen['on_more'])
  await until(lambda: instances['decl-feed/c'] is not crashed)
  await until(lambda: seen['on_more'].count(('c', 0)) == 2)
  instances['decl-feed/c'].value.set(9)
  await until(lambda: ('c', 9) in seen['on_more'])
  info = runtime.get(Watcher, 'w')
  assert info is not None and info.status == 'running'


class Emitter(Process[BaseParams], name='decl-emitter'):
  """Publishes on its feed's Stream in its loop's first run, which its handler follows."""

  @Handle.require(Feed, calls=[Feed.emit], reads=[Feed.ticks])
  def feed(self) -> str:
    """Feed `a`."""
    return 'a'

  @Process.loop()
  async def first(self):
    """Make the feed publish 42."""
    await self.feed.call(Feed.emit, 42)

  @Process.on(feed, Feed.ticks)
  async def on_tick(self, tick: int):
    """Record the tick."""
    record('emitted', tick)


async def test_handlers_subscribe_before_the_first_loop_run(
  runtime: Runtime, until: Until
):
  await runtime.start(Emitter, 'e')
  await until(lambda: seen.get('emitted') == [42])


class Slow(Process[BaseParams], name='decl-slow'):
  """Falls behind its feed's ticks with an inbox of one."""

  @Handle.require(Feed, reads=[Feed.ticks])
  def feed(self) -> str:
    """Feed `a`."""
    return 'a'

  @Process.on(feed, Feed.ticks, queue_size=1, overflow='fail')
  async def on_tick(self, tick: int):
    """Take a while per tick."""
    await asyncio.sleep(0.2)


async def test_a_full_inbox_ends_the_attempt_with_overflow(
  runtime: Runtime, until: Until
):
  await runtime.start(Slow, 's')
  await until(lambda: 'decl-feed/a' in instances)
  await asyncio.sleep(0.05)
  for tick in range(5):
    instances['decl-feed/a'].ticks.publish(tick)
  await until(lambda: (i := runtime.get(Slow, 's')) is not None and i.error is not None)
  info = runtime.get(Slow, 's')
  assert info is not None and info.error is not None
  assert info.error.startswith(Overflow.__name__)


class Failing(Process[BaseParams], name='decl-failing'):
  """A setup or a loop that fails, on demand; its shutdown is recorded."""

  async def setup(self):
    """Fail or hang if asked."""
    if seen.get('fail') == ['setup']:
      raise ValueError('setup failed')
    if seen.get('fail') == ['hang']:
      record('setup', 'hanging')
      await asyncio.Event().wait()

  @Process.loop()
  async def body(self):
    """Fail if asked."""
    record('body', True)
    if seen.get('fail') == ['body']:
      raise ValueError('boom')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    """Record the reason."""
    record('shutdown', reason)


async def test_a_setup_failure_ends_the_attempt_without_shutdown(
  runtime: Runtime, until: Until
):
  record('fail', 'setup')
  await runtime.start(Failing, 'f')
  await until(lambda: (info := runtime.get(Failing, 'f')) is not None and info.error is not None)
  info = runtime.get(Failing, 'f')
  assert info is not None and info.error == 'ValueError: setup failed'
  await until(lambda: (i := runtime.get(Failing, 'f')) is not None and i.status == 'error')
  assert 'shutdown' not in seen and 'body' not in seen


async def test_a_stop_during_setup_ends_the_attempt_without_shutdown(
  runtime: Runtime, until: Until
):
  record('fail', 'hang')
  await runtime.start(Failing, 'f')
  await until(lambda: 'setup' in seen)
  await runtime.stop(Failing, 'f')
  assert 'shutdown' not in seen and 'body' not in seen


async def test_a_stop_after_setup_runs_shutdown(runtime: Runtime, until: Until):
  await runtime.start(Failing, 'f')
  await until(lambda: 'body' in seen)
  await runtime.stop(Failing, 'f')
  assert seen['shutdown'] == ['requested']


async def test_a_body_error_ends_the_attempt_unwrapped(runtime: Runtime, until: Until):
  record('fail', 'body')
  await runtime.start(Failing, 'f')
  await until(lambda: 'shutdown' in seen)
  # The attempt's error is recorded once its cleanup has finished, after `shutdown`.
  await until(lambda: (info := runtime.get(Failing, 'f')) is not None and info.error is not None)
  info = runtime.get(Failing, 'f')
  assert info is not None and info.error == 'ValueError: boom'
  assert seen['shutdown'] == ['error']


class Hider(Process[BaseParams], name='decl-hider'):
  """Swallows an undeclared call in `setup()`; its loop records whether it ran."""

  @Handle.require(Feed, calls=[], reads=[Feed.value])
  def feed(self) -> str:
    """Feed `a`."""
    return 'a'

  async def setup(self):
    """Call what isn't declared, and swallow the error."""
    try:
      await self.feed.call(Feed.emit, 1)
    except Exception:
      record('swallowed', True)

  @Process.loop()
  async def body(self):
    """Record the run."""
    record('hider body', True)


async def test_an_undeclared_use_in_setup_ends_the_attempt_before_the_loops(
  runtime: Runtime, until: Until
):
  await runtime.start(Hider, 'h')
  await until(
    lambda: (i := runtime.get(Hider, 'h')) is not None and i.error is not None
  )
  info = runtime.get(Hider, 'h')
  assert info is not None and info.error is not None
  assert info.error.startswith(
    'UndeclaredUse: decl-hider/h: Hider.feed calls Feed.emit'
  )
  assert seen['swallowed'] == [True] and 'hider body' not in seen


class Bare(Process[BaseParams], name='decl-bare'):
  """Declares no loops or handlers and writes no `run()`."""


async def test_a_process_without_loops_must_define_run(runtime: Runtime, until: Until):
  await runtime.start(Bare, 'b')
  await until(lambda: (i := runtime.get(Bare, 'b')) is not None and i.error is not None)
  info = runtime.get(Bare, 'b')
  assert info is not None and info.error == (
    'NotImplementedError: Bare declares no loops or handlers, so it must define run()'
  )


async def test_task_key_is_name_and_id(runtime: Runtime, until: Until):
  watcher = await start_watcher(runtime, until)
  assert watcher.task_key == 'decl-watcher/w'
