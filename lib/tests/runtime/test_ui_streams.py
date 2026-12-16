"""`ui` Streams: the opt-in flag, the runtime's Tap and Stream events."""

from typing_extensions import Any, cast
import asyncio

import pytest

from tribulnation.engine.process import BaseParams, Process, RestartPolicy, Stream
from tribulnation.engine.runtime import Events, Runtime, StreamUpdate
from tribulnation.engine.runtime.events import Tap

from conftest import Until

runs: dict[str, int] = {}
"""Runs so far, by task id."""


class Announcer(Process[BaseParams]):
  """Publishes on a shown and a hidden Stream, then fails once to restart."""

  restart = RestartPolicy(on='error', max_attempts=2)
  fills = Stream[int](ui=True)
  book = Stream[int]()

  async def run(self):
    runs[self.id] = runs.get(self.id, 0) + 1
    for n in range(3):
      self.fills.publish(n)
      self.book.publish(n)
    if runs[self.id] == 1:
      raise RuntimeError('once')
    await asyncio.Event().wait()


def test_ui_defaults_to_false_and_can_opt_in():
  assert Stream[int]().ui is False
  assert Announcer.fills.ui is True
  assert Announcer.book.ui is False


def test_publish_stream_without_handlers_returns():
  events = Events()
  update = StreamUpdate(process='p', id='a', attempt=1, name='s', event=1, ts=0.0)

  events.publish_stream(update)


def test_tap_hands_events_to_handlers_and_never_ends():
  events = Events()
  attempt = cast(Any, type('A', (), {'number': 2}))()
  attempt.task = type('T', (), {'id': 'a', 'process': Announcer})()
  updates: list[StreamUpdate] = []
  tap = Tap(events, attempt, 'fills')

  assert tap.push(0) is True
  events.stream_handlers.append(updates.append)
  assert tap.push(1) is True
  tap.fail(RuntimeError('ended'))
  assert tap.push(2) is True

  assert [(u.process, u.id, u.attempt, u.name, u.event) for u in updates] == [
    ('announcer', 'a', 2, 'fills', 1),
    ('announcer', 'a', 2, 'fills', 2),
  ]


@pytest.mark.asyncio
async def test_only_ui_streams_reach_handlers_in_order_per_attempt(
  runtime: Runtime, until: Until
):
  updates: list[StreamUpdate] = []
  runtime.events.stream_handlers.append(updates.append)

  await runtime.start(Announcer, 'a')
  await until(lambda: len(updates) == 6)

  assert [(u.attempt, u.name, u.event) for u in updates] == [
    (1, 'fills', 0),
    (1, 'fills', 1),
    (1, 'fills', 2),
    (2, 'fills', 0),
    (2, 'fills', 1),
    (2, 'fills', 2),
  ]
  assert {(u.process, u.id) for u in updates} == {('announcer', 'a')}
  assert updates[0].ts <= updates[-1].ts


@pytest.mark.asyncio
async def test_a_failing_handler_does_not_break_the_publisher(
  runtime: Runtime, until: Until
):
  def boom(update: StreamUpdate):
    raise ValueError('handler')

  updates: list[StreamUpdate] = []
  runtime.events.stream_handlers.extend([boom, updates.append])

  await runtime.start(Announcer, 'b')
  await until(lambda: len(updates) == 6)

  assert runtime.get(Announcer, 'b') is not None
