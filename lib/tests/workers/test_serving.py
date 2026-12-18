"""`Serving` forgets a Stream subscription from another worker once it ends it."""

from typing_extensions import Any, cast
from types import SimpleNamespace

import pytest

from tribulnation.engine.runtime import Key
from tribulnation.engine.runtime.streams import LocalPublisher
from tribulnation.engine.workers import serving
from tribulnation.engine.workers.protocol import Connection
from tribulnation.engine.workers.serving import Serving

pytestmark = pytest.mark.asyncio

KEY = Key('source', 'shared')


def subscribed() -> tuple[Serving, LocalPublisher[Any]]:
  """A `Serving` with one running attempt of `KEY`, its `ticks` subscribed to by a follower."""
  publisher = LocalPublisher[Any]()
  attempt = SimpleNamespace(number=1, publishers={'ticks': publisher})
  task = SimpleNamespace(replica=False, status='running', attempt=attempt)
  runtime = SimpleNamespace(tasks={KEY: task})
  server = Serving(cast(Any, runtime), 'unused')
  follower = Connection('worker 1', lambda connection, message: None)
  server.serve(follower, ('subscribe', 7, KEY, 1, 'ticks'))
  assert len(server.forwarders) == 1
  return server, publisher


async def test_a_stream_ended_by_its_attempt_is_forgotten():
  server, publisher = subscribed()
  publisher.close(RuntimeError('attempt released'))
  assert server.forwarders == {}


async def test_an_overflowing_stream_is_forgotten(monkeypatch: pytest.MonkeyPatch):
  monkeypatch.setattr(serving, 'STREAM_BACKLOG', 0)
  server, publisher = subscribed()
  publisher.publish(1)
  publisher.publish(2)
  assert server.forwarders == {}
  assert publisher.inboxes == []
