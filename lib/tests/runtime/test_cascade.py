"""Explicit stops cascade to dependents first; restarts and crashes don't (docs: concepts/supervision.md#stops)."""

from typing_extensions import Any
import asyncio

import pytest

from tribulnation.engine.process import BaseParams, Handle, Process, StopReason
from tribulnation.engine.runtime import Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

events: list[str] = []


@pytest.fixture(autouse=True)
def reset():
  events.clear()


class Base(Process[BaseParams], name='cascade-base'):
  async def run(self):
    events.append('base run')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'base shutdown {reason}')


class Mid(Process[BaseParams], name='cascade-mid'):
  """Auto-started, and would be auto-stopped at once if nothing prevented it."""

  unneeded_grace = 0.0

  @Handle.require(Base)
  def base(self) -> str:
    return 'b'

  async def run(self):
    events.append('mid run')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'mid shutdown {reason}, base {self.base.status}')


class Top(Process[BaseParams], name='cascade-top'):
  @Handle.require(Mid)
  def mid(self) -> str:
    return 'm'

  async def run(self):
    events.append('top run')
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    events.append(f'top shutdown {reason}, mid {self.mid.status}')


class Blocked(Process[BaseParams], name='cascade-blocked'):
  """Waits forever: its requirement never holds."""

  @Handle.require(Base, when=lambda h: False)
  def base(self) -> str:
    return 'b'

  async def run(self):
    events.append('blocked run')


def status(runtime: Runtime, process: type[Process[Any]], id: str) -> str | None:
  """A task's status, if it exists."""
  info = runtime.get(process, id)
  return None if info is None else info.status


async def test_stop_cascades_to_dependents_first(runtime: Runtime, until: Until):
  actions: list[str] = []
  runtime.events.control_handlers.append(lambda a: actions.append(str(a)))
  await runtime.start(Base, 'b')
  await runtime.start(Top, 't')
  await runtime.start(Blocked, 'x')
  await until(
    lambda: 'top run' in events and status(runtime, Blocked, 'x') == 'waiting'
  )
  actions.clear()

  await runtime.stop(Base, 'b')

  assert events[-3:] == [
    'top shutdown requested, mid running',
    'mid shutdown requested, base running',
    'base shutdown requested',
  ]
  assert actions[0] == 'stop cascade-base/b by api'
  assert sorted(actions[1:3]) == [
    'stop cascade-blocked/x by api (requires cascade-base/b)',
    'stop cascade-top/t by api (requires cascade-mid/m)',
  ]
  assert actions[3:] == ['stop cascade-mid/m by api (requires cascade-base/b)']
  for process, id in [(Base, 'b'), (Mid, 'm'), (Top, 't'), (Blocked, 'x')]:
    info = runtime.get(process, id)
    assert info is not None and info.status == 'stopped'
    # The blocked task never ran, so its latest attempt has no reason.
    assert info.stop_reason == (None if process is Blocked else 'requested')
  await asyncio.sleep(0.05)
  assert not any(a.startswith('auto-stop') for a in actions)


async def test_concurrent_stops_share_one_cascade(runtime: Runtime, until: Until):
  await runtime.start(Base, 'b')
  await runtime.start(Top, 't')
  await until(lambda: 'top run' in events)
  await asyncio.gather(runtime.stop(Base, 'b'), runtime.stop(Base, 'b'))
  assert events.count('top shutdown requested, mid running') == 1
  assert events.count('base shutdown requested') == 1


async def test_restarting_a_dependency_does_not_cascade(runtime: Runtime, until: Until):
  await runtime.start(Base, 'b')
  await runtime.start(Top, 't')
  await until(lambda: 'top run' in events)
  await runtime.restart(Base, 'b')
  await until(lambda: events.count('top run') == 2)
  shutdowns = [e for e in events if 'shutdown' in e and not e.startswith('base')]
  assert [e.split(',')[0] for e in shutdowns] == [
    'mid shutdown dependency',
    'top shutdown dependency',
  ]
  for process, id in [(Base, 'b'), (Mid, 'm'), (Top, 't')]:
    assert status(runtime, process, id) == 'running'
