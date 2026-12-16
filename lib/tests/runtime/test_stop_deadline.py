"""Runs that ignore cancellation are cancelled again, then abandoned past `stop_timeout` (engine#41)."""

from typing_extensions import Any, cast
import asyncio

import pytest

from tribulnation.engine.process import (
  AlreadyRunning,
  BaseParams,
  Handle,
  Process,
  StopReason,
)
from tribulnation.engine.runtime import LogEntry, Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

events: list[str] = []
release = asyncio.Event()
"""Set to let a `Stubborn` run end on its next cancellation."""


@pytest.fixture(autouse=True)
def reset():
  events.clear()
  release.clear()


class Feed(Process[BaseParams], name='deadline-feed'):
  async def run(self):
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'feed shutdown {reason}')


class SwallowsOnce(Process[BaseParams], name='deadline-swallows-once'):
  """Catches the first cancellation and keeps looping, like `wait_for` on Python 3.11."""

  stop_timeout = 1.0

  async def run(self):
    try:
      await asyncio.Event().wait()
    except asyncio.CancelledError:
      events.append('swallowed')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'shutdown {reason}')


class Stubborn(Process[BaseParams], name='deadline-stubborn'):
  """Swallows every cancellation until `release` is set."""

  stop_timeout = 0.3

  @Handle.require(Feed)
  def feed(self) -> str:
    return 'f'

  async def run(self):
    while True:
      try:
        await asyncio.sleep(1)
      except asyncio.CancelledError:
        if release.is_set():
          raise

  async def shutdown(self, reason: StopReason):
    events.append(f'shutdown {reason}')


class SlowFinally(Process[BaseParams], name='deadline-slow-finally'):
  """Cleans up in `run`'s `finally`, which a repeated cancellation cuts short."""

  async def run(self):
    try:
      await asyncio.Event().wait()
    finally:
      events.append('finally started')
      await asyncio.sleep(1)
      events.append('finally done')

  async def shutdown(self, reason: StopReason):
    events.append(f'shutdown {reason}')


async def unstick(runtime: Runtime, until: Until):
  """Let every stuck run end, so the runtime can exit."""
  release.set()
  await until(
    lambda: not any(t.attempt and t.attempt.stuck for t in runtime.tasks.values())
  )


async def test_swallowed_cancellation_is_retried(runtime: Runtime, until: Until):
  entries: list[LogEntry] = []
  runtime.events.log_handlers.append(entries.append)
  await runtime.start(SwallowsOnce, 'a')
  await until(
    lambda: (
      (info := runtime.get(SwallowsOnce, 'a')) is not None and info.status == 'running'
    )
  )
  async with asyncio.timeout(1):
    await runtime.stop(SwallowsOnce, 'a')
  info = runtime.get(SwallowsOnce, 'a')
  assert info is not None and (info.status, info.error) == ('stopped', None)
  assert events == ['swallowed', 'shutdown requested']
  assert any(e.msg == 'run ended after 2 cancellations' for e in entries)


async def test_ignored_stop_is_abandoned_at_the_deadline(
  runtime: Runtime, until: Until
):
  await runtime.start(Stubborn, 's')
  await until(
    lambda: (
      (info := runtime.get(Stubborn, 's')) is not None and info.status == 'running'
    )
  )
  loop = asyncio.get_running_loop()
  started = loop.time()
  async with asyncio.timeout(2):
    await runtime.stop(Stubborn, 's')
  assert 0.3 <= loop.time() - started < 1.0
  info = runtime.get(Stubborn, 's')
  assert info is not None and info.status == 'error'
  assert info.error is not None and 'abandoned' in info.error
  assert events == ['shutdown requested']
  # The abandoned run may still be trading: the key can't start again meanwhile.
  with pytest.raises(AlreadyRunning, match='ignored its stop'):
    await runtime.start(Stubborn, 's')
  await unstick(runtime, until)
  await runtime.start(Stubborn, 's')


async def test_stuck_dependent_doesnt_block_its_dependency_stop(
  runtime: Runtime, until: Until
):
  await runtime.start(Stubborn, 's')
  await until(
    lambda: (
      (info := runtime.get(Stubborn, 's')) is not None and info.status == 'running'
    )
  )
  async with asyncio.timeout(2):
    await runtime.stop(Feed, 'f')
  feed, stubborn = runtime.get(Feed, 'f'), runtime.get(Stubborn, 's')
  assert feed is not None and feed.status == 'stopped'
  assert stubborn is not None and stubborn.status == 'error'
  assert events == ['shutdown requested', 'feed shutdown requested']
  await unstick(runtime, until)


async def test_stuck_dependent_isnt_recovered_after_dependency_loss(
  runtime: Runtime, until: Until
):
  await runtime.start(Stubborn, 's')
  await until(
    lambda: (
      (info := runtime.get(Stubborn, 's')) is not None and info.status == 'running'
    )
  )
  await runtime.restart(Feed, 'f')
  await until(
    lambda: (info := runtime.get(Stubborn, 's')) is not None and info.status == 'error'
  )
  info = runtime.get(Stubborn, 's')
  assert info is not None and info.attempt == 1 and info.stop_reason == 'dependency'
  await unstick(runtime, until)


async def test_shutdown_completes_past_a_stuck_task(until: Until):
  async with asyncio.timeout(2):
    async with Runtime(cast(Any, None)) as runtime:
      await runtime.start(Stubborn, 's')
      await until(
        lambda: (
          (info := runtime.get(Stubborn, 's')) is not None and info.status == 'running'
        )
      )
  info = runtime.get(Stubborn, 's')
  assert info is not None and info.status == 'error'
  assert sorted(events) == ['feed shutdown shutdown', 'shutdown shutdown']
  await unstick(runtime, until)


async def test_cleanup_belongs_in_shutdown_not_in_finally(
  runtime: Runtime, until: Until
):
  """A `finally` that awaits past the re-cancel interval is cut short; `shutdown()` isn't."""
  await runtime.start(SlowFinally, 'a')
  await until(
    lambda: (
      (info := runtime.get(SlowFinally, 'a')) is not None and info.status == 'running'
    )
  )
  async with asyncio.timeout(1):
    await runtime.stop(SlowFinally, 'a')
  info = runtime.get(SlowFinally, 'a')
  assert info is not None and info.status == 'stopped'
  assert events == ['finally started', 'shutdown requested']
