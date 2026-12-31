"""Attempts, stops, cleanup and restarts of a single task (docs: internals/task-lifecycle.md#running-and-ending)."""

import asyncio
import logging
from dataclasses import dataclass

from typing_extensions import Any, cast

import pydantic
import pytest

from tribulnation.engine.process import (
  AlreadyRunning,
  BaseParams,
  Process,
  RestartLimit,
  RestartPolicy,
  State,
  StopReason,
)
from tribulnation.engine.runtime import Key, LogEntry, Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio


class WorkerParams(BaseParams):
  fail: bool = False
  block: bool = True


events: list[str] = []


class Worker(Process[WorkerParams]):
  Params = WorkerParams
  count = State[int](0)

  async def run(self):
    self.count.set(self.count() + 1)
    events.append(f'run count={self.count()}')
    if self.params.fail:
      raise RuntimeError('boom')
    if self.params.block:
      await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'shutdown {reason}')


@pytest.fixture(autouse=True)
def reset_events():
  events.clear()


async def test_normal_return_cleans_up_as_requested(runtime: Runtime):
  await runtime.start(Worker, 'a', Worker.Params(block=False))
  await runtime.wait()
  info = runtime.get(Worker, 'a')
  assert info is not None
  assert (info.status, info.stop_reason, info.attempt) == ('stopped', 'requested', 1)
  assert events == ['run count=1', 'shutdown requested']


async def test_stop_cancels_run_and_cleans_up(runtime: Runtime, until: Until):
  await runtime.start(Worker, 'a', {'block': True})
  await until(lambda: events == ['run count=1'])
  await runtime.stop(Worker, 'a')
  info = runtime.get(Worker, 'a')
  assert info is not None and info.status == 'stopped'
  assert events == ['run count=1', 'shutdown requested']


async def test_duplicate_start_fails(runtime: Runtime):
  await runtime.start(Worker, 'a')
  with pytest.raises(AlreadyRunning):
    await runtime.start(Worker, 'a')


async def test_params_are_validated(runtime: Runtime):
  with pytest.raises(pydantic.ValidationError):
    await runtime.start(Worker, 'a', {'fail': 'not a bool'})
  with pytest.raises(TypeError):
    await runtime.start(Worker, 'a', Other.Params())  # type: ignore[arg-type]


async def test_unknown_params_are_refused(runtime: Runtime):
  # Dropped silently otherwise: a typo, or a param the running code doesn't know yet.
  with pytest.raises(pydantic.ValidationError, match='Extra inputs'):
    await runtime.start(Worker, 'a', {'fial': True})


class OtherParams(BaseParams):
  pass


class Other(Process[OtherParams]):
  Params = OtherParams


async def test_error_without_restart_ends_in_error(runtime: Runtime):
  await runtime.start(Worker, 'a', Worker.Params(fail=True))
  await runtime.wait()
  info = runtime.get(Worker, 'a')
  assert info is not None
  assert (info.status, info.stop_reason) == ('error', 'error')
  assert info.error == 'RuntimeError: boom'
  assert info.traceback is not None and 'raise RuntimeError' in info.traceback
  assert events == ['run count=1', 'shutdown error']


class Retrying(Worker):
  restart = RestartPolicy(on='error', max_attempts=3)


async def test_restart_budget_and_state_reset(runtime: Runtime):
  await runtime.start(Retrying, 'a', Retrying.Params(fail=True))
  await runtime.wait()
  info = runtime.get(Retrying, 'a')
  assert info is not None and (info.status, info.attempt) == ('error', 3)
  # Each attempt starts from the State default, and cleans up before the next.
  assert events == ['run count=1', 'shutdown error'] * 3


class Windowed(Worker):
  restart = RestartPolicy(on='always', limit=RestartLimit(max_restarts=2, within=60))


async def test_rolling_restart_budget(runtime: Runtime):
  await runtime.start(Windowed, 'a', Windowed.Params(block=False))
  await runtime.wait()
  info = runtime.get(Windowed, 'a')
  assert info is not None and (info.status, info.attempt) == ('error', 3)


class Slow(Process[BaseParams]):
  shutdown_timeout = 0.05
  release = asyncio.Event()

  async def run(self):
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append('cleaning')
    while True:
      try:
        await Slow.release.wait()
        return
      except asyncio.CancelledError:
        events.append('ignored cancel')


async def test_cleanup_overrun_stops_and_blocks_the_key(runtime: Runtime, until: Until):
  Slow.release = asyncio.Event()
  await runtime.start(Slow, 'a')
  await until(lambda: (runtime.get(Slow, 'a') or Fail).status == 'running')
  await runtime.stop(Slow, 'a')
  info = runtime.get(Slow, 'a')
  assert info is not None and info.status == 'stopped'
  with pytest.raises(AlreadyRunning, match='cleaning up'):
    await runtime.start(Slow, 'a')
  Slow.release.set()
  await until(lambda: runtime.tasks[Key('slow', 'a')].late_cleanup.done())  # type: ignore[union-attr]
  await runtime.start(Slow, 'a')


class Shielded(Process[BaseParams]):
  async def run(self):
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'cleanup start {reason}')
    await asyncio.sleep(0.05)
    events.append('cleanup end')


async def test_repeated_stops_dont_interrupt_cleanup(runtime: Runtime, until: Until):
  await runtime.start(Shielded, 'a')
  await until(lambda: (runtime.get(Shielded, 'a') or Fail).status == 'running')
  first = asyncio.create_task(runtime.stop(Shielded, 'a'))
  await until(lambda: events == ['cleanup start requested'])
  second = asyncio.create_task(runtime.stop(Shielded, 'a'))
  first.cancel()  # cancelling a caller doesn't cancel the cleanup
  await second
  assert events == ['cleanup start requested', 'cleanup end']


async def test_restart_resets_with_new_params(runtime: Runtime, until: Until):
  await runtime.start(Worker, 'a')
  await until(lambda: events == ['run count=1'])
  info = await runtime.restart(Worker, 'a', Worker.Params(block=False))
  assert info.params == Worker.Params(block=False)
  await runtime.wait()
  assert events == [
    'run count=1',
    'shutdown requested',
    'run count=1',
    'shutdown requested',
  ]


async def test_restart_with_invalid_params_leaves_the_task_running(
  runtime: Runtime, until: Until
):
  await runtime.start(Worker, 'a')
  await until(lambda: events == ['run count=1'])
  with pytest.raises(pydantic.ValidationError):
    await runtime.restart(Worker, 'a', {'block': [1]})
  info = runtime.get(Worker, 'a')
  assert info is not None and info.status == 'running'
  assert info.params == Worker.Params()
  assert events == ['run count=1']


class LabelParams(BaseParams):
  label: str


class Labeled(Process[LabelParams]):
  """Records the params it sees in `__init__` and in `run`."""

  Params = LabelParams

  def __init__(self):
    events.append(f'init {self.params.label}')

  async def run(self):
    events.append(f'run {self.params.label}')
    await asyncio.Event().wait()


async def test_params_are_injected_per_attempt(runtime: Runtime, until: Until):
  """Each attempt's instance gets its task's params, from `__init__` on."""
  await runtime.start(Labeled, 'a', Labeled.Params(label='first'))
  await until(lambda: events == ['init first', 'run first'])
  attempt = runtime.tasks[Key('labeled', 'a')].attempt
  assert attempt is not None and attempt.instance.params == Labeled.Params(
    label='first'
  )
  await runtime.restart(Labeled, 'a', Labeled.Params(label='second'))
  await until(lambda: len(events) == 4)
  assert events[2:] == ['init second', 'run second']
  attempt = runtime.tasks[Key('labeled', 'a')].attempt
  assert attempt is not None and attempt.instance.params == Labeled.Params(
    label='second'
  )


async def test_shutdown_reason_on_exit(until: Until):
  async with Runtime(cast(Any, None)) as runtime:
    await runtime.start(Worker, 'a')
    await until(lambda: events == ['run count=1'])
  assert events == ['run count=1', 'shutdown shutdown']


class Fail:
  """Stand-in for a missing task in status checks."""

  status = None


@dataclass
class Unbuildable(Process[BaseParams]):
  """Its constructor fails, in `__post_init__`."""

  def __post_init__(self):
    raise ValueError('extra setup failed')

  async def run(self): ...


async def test_failing_constructor_ends_in_error(runtime: Runtime, until: Until):
  await runtime.start(Unbuildable, 'a')
  await until(lambda: (runtime.get(Unbuildable, 'a') or Fail).status == 'error')
  info = runtime.get(Unbuildable, 'a')
  assert info is not None and info.error is not None and 'extra setup' in info.error
  await runtime.start(Unbuildable, 'a')  # the key isn't blocked


@dataclass
class NeedsArgument(Process[BaseParams]):
  extra: int

  async def run(self): ...


async def test_processes_needing_arguments_are_rejected(runtime: Runtime):
  with pytest.raises(TypeError, match='no arguments, but requires extra'):
    await runtime.start(NeedsArgument, 'a')


@dataclass
class Mixin:
  """A mixin with its own dataclass `__init__`, before `Process` in the MRO."""

  greeting: str = 'hi'


class Mixed(Mixin, Process[BaseParams]):
  async def run(self):
    events.append(f'mixed {self.greeting}')
    await asyncio.Event().wait()


class Plain(Process[BaseParams]):
  def __init__(self):
    self.seen = f'{self.id} {type(self.sdk).__name__} {self.log.name}'

  async def run(self):
    events.append(f'plain {self.seen}')
    await asyncio.Event().wait()


async def test_mixins_with_their_own_init(runtime: Runtime, until: Until):
  await runtime.start(Mixed, 'a')
  await until(lambda: events == ['mixed hi'])


async def test_init_reads_injected_attributes(runtime: Runtime, until: Until):
  await runtime.start(Plain, 'a')
  await until(lambda: len(events) == 1)
  assert events[0].startswith('plain a NoneType ')


async def test_failing_handlers_dont_break_tasks(runtime: Runtime):
  def fail(_: object):
    raise RuntimeError('handler bug')

  runtime.events.change_handlers.append(fail)
  runtime.events.log_handlers.append(fail)
  runtime.events.control_handlers.append(fail)

  class Chatty(Process[BaseParams]):
    async def run(self):
      self.log.info('still fine')
      events.append('ran')

  await runtime.start(Chatty, 'a')
  await runtime.wait()
  info = runtime.get(Chatty, 'a')
  assert info is not None and info.status == 'stopped'
  assert events == ['ran']


class Verbose(Process[BaseParams]):
  async def run(self):
    self.log.debug('detail')
    self.log.info('summary')


@pytest.mark.parametrize(
  ('level', 'expected'),
  [(logging.INFO, ['summary']), (logging.DEBUG, ['detail', 'summary'])],
)
async def test_log_level_applies_to_owned_loggers_only(level: int, expected: list[str]):
  root = logging.getLogger()
  before = root.level
  entries: list[LogEntry] = []
  async with Runtime(cast(Any, None), log_level=level) as runtime:
    assert root.level == before
    runtime.events.log_handlers.append(entries.append)
    await runtime.start(Verbose, 'v')
    await runtime.wait()
  assert [e.msg for e in entries if e.logger.endswith('.Verbose')] == expected
  assert logging.getLogger(Verbose.__module__ + '.Verbose').level == logging.NOTSET


class Delayed(Worker):
  restart = RestartPolicy(on='error', delay=0.05, max_attempts=2)


async def test_status_sequence_with_restart_delay(runtime: Runtime):
  statuses: list[str] = []
  runtime.events.change_handlers.append(lambda info: statuses.append(info.status))
  await runtime.start(Delayed, 'a', Delayed.Params(fail=True))
  await runtime.wait()
  assert statuses == [
    'starting', 'running', 'stopping',
    'starting', 'running', 'stopping',
    'error',
  ]  # fmt: skip


async def test_backoff_delay_sequence():
  policy = RestartPolicy(on='error', delay=5, backoff=2, max_delay=30)
  assert [policy.delay_before(n) for n in range(1, 6)] == [5, 10, 20, 30, 30]
  assert policy.longest_delay == 30
  constant = RestartPolicy(on='error', delay=5)
  assert [constant.delay_before(n) for n in (1, 2, 10)] == [5, 5, 5]
  assert constant.longest_delay == 5


async def test_backoff_stays_capped_after_thousands_of_failures():
  """A task that keeps failing for days waits `max_delay`, with no overflow."""
  policy = RestartPolicy(on='error', delay=5, backoff=2, max_delay=120)
  assert policy.delay_before(5000) == 120
  no_delay = RestartPolicy(on='error', backoff=2)
  assert no_delay.delay_before(5000) == 0


async def test_jitter_spreads_the_delay():
  """Each wait is the backed-off, capped delay times a factor within 1 ± jitter."""
  policy = RestartPolicy(on='error', delay=5, backoff=2, max_delay=30, jitter=0.5)
  bounds: list[tuple[float, float]] = []

  def low(a: float, b: float) -> float:
    bounds.append((a, b))
    return a

  assert [policy.delay_before(n, uniform=low) for n in (1, 4)] == [2.5, 15]
  assert bounds == [(0.5, 1.5), (0.5, 1.5)]
  assert policy.delay_before(1, uniform=lambda a, b: b) == 7.5
  assert all(2.5 <= policy.delay_before(1) <= 7.5 for _ in range(200))
  assert policy.longest_delay == 45
  assert RestartPolicy(on='error', delay=5).delay_before(1, uniform=low) == 5


@pytest.mark.parametrize(
  'kwargs',
  [
    {'backoff': 0.5},
    {'backoff': float('inf')},
    {'delay': 2, 'max_delay': 1},
    {'max_delay': float('inf')},
    {'reset_after': -1},
    {'jitter': -0.1},
    {'jitter': 1},
    {'jitter': float('nan')},
  ],
)
async def test_backoff_validation(kwargs: dict[str, Any]):
  with pytest.raises(ValueError):
    RestartPolicy(on='error', **kwargs)


def record_pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
  """Replace the restart pause with one that records its delay and returns at once."""
  from tribulnation.engine.runtime import supervisor

  delays: list[float] = []

  async def pause(task: Any, delay: float) -> bool:
    delays.append(delay)
    return True

  monkeypatch.setattr(supervisor, 'pause', pause)
  return delays


class BackingOff(Worker):
  restart = RestartPolicy(on='error', delay=1, backoff=2, max_delay=4, max_attempts=5)


async def test_crash_loop_backs_off(runtime: Runtime, monkeypatch: pytest.MonkeyPatch):
  delays = record_pauses(monkeypatch)
  await runtime.start(BackingOff, 'a', BackingOff.Params(fail=True))
  await runtime.wait()
  info = runtime.get(BackingOff, 'a')
  assert info is not None and (info.status, info.attempt) == ('error', 5)
  assert delays == [1, 2, 4, 4]


class Resetting(Worker):
  restart = RestartPolicy(on='error', delay=1, backoff=2, reset_after=0, max_attempts=4)


async def test_long_enough_attempt_resets_backoff(
  runtime: Runtime, monkeypatch: pytest.MonkeyPatch
):
  delays = record_pauses(monkeypatch)
  await runtime.start(Resetting, 'a', Resetting.Params(fail=True))
  await runtime.wait()
  # Every attempt ran for at least `reset_after` (0 s), so each restart is a first one.
  assert delays == [1, 1, 1]


async def test_explicit_restart_resets_backoff(
  runtime: Runtime, monkeypatch: pytest.MonkeyPatch
):
  delays = record_pauses(monkeypatch)
  await runtime.start(BackingOff, 'a', BackingOff.Params(fail=True))
  await runtime.wait()
  await runtime.start(BackingOff, 'a', BackingOff.Params(fail=True))
  await runtime.wait()
  assert delays == [1, 2, 4, 4] * 2
