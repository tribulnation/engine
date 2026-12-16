"""Stream feed: selectors, bounded subscriber queues, SSE framing and the websocket merge."""

from collections.abc import AsyncIterator
from typing_extensions import Any, cast
import asyncio
import json

import pytest

from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.streams import (
  Selector,
  StreamFeed,
  feed_socket,
  parse_selectors,
  sse_frames,
  task_selectors,
)
from tribulnation.engine.process import BaseParams, Process, Stream
from tribulnation.engine.runtime import Runtime, StreamUpdate


def update(
  n: int, *, process: str = 'p', id: str = 'a', name: str = 's'
) -> StreamUpdate:
  """A Stream event `n`."""
  return StreamUpdate(
    process=process, id=id, attempt=1, name=name, event=n, ts=float(n)
  )


def test_selectors_parse_patterns_with_missing_parts_matching_all():
  assert Selector.parse('*') == Selector()
  assert Selector.parse('order-manager/*:events') == Selector(
    'order-manager', '*', 'events'
  )
  assert Selector.parse('maker') == Selector('maker', '*', '*')
  assert Selector.parse('maker/a:perp:BTC:*') == Selector('maker', 'a:perp:BTC', '*')
  assert parse_selectors(' a/x:s, ,b ') == [Selector('a', 'x', 's'), Selector('b')]
  assert parse_selectors('') == []
  assert task_selectors([], []) == [Selector()]
  assert task_selectors(['a/x', 'b/y'], ['s']) == [
    Selector('a', 'x', 's'),
    Selector('b', 'y', 's'),
  ]

  selector = Selector('p-*', '*', 'fills')
  assert selector.matches(update(0, process='p-1', name='fills'))
  assert not selector.matches(update(0, process='q', name='fills'))
  assert not selector.matches(update(0, process='p-1', name='book'))


def test_feed_delivers_to_matching_subscribers_and_counts_drops():
  feed = StreamFeed(start=lambda process, id: 3, queue_size=2)
  everything = feed.subscribe([Selector()])
  only_b = feed.subscribe([Selector(id='b')])

  for n in range(4):
    feed.published(update(n))
  feed.published(update(9, id='b'))

  assert everything.queue.qsize() == 2 and everything.dropped == 3
  assert only_b.queue.qsize() == 1 and only_b.dropped == 0
  seq, event = only_b.queue.get_nowait()
  assert seq == 5
  assert event == {
    't': 'stream',
    'key': 'p/b',
    'start': 3,
    'attempt': 1,
    'name': 's',
    'data': 9,
    'ts': 9.0,
    'truncated': False,
  }
  assert everything.take_dropped() == 0
  everything.queue.get_nowait()
  everything.queue.get_nowait()
  assert everything.take_dropped() == 3
  assert everything.take_dropped() == 0

  feed.unsubscribe(everything)
  feed.unsubscribe(only_b)
  seq_before = feed.seq
  feed.published(update(10))
  assert feed.seq == seq_before


@pytest.mark.asyncio
async def test_sse_frames_events_drops_and_pings():
  feed = StreamFeed(start=lambda process, id: 1, queue_size=2)
  frames = sse_frames(feed, [Selector()], ping=0.01)

  assert await anext(frames) == ': subscribed\n\n'
  for n in range(5):
    feed.published(update(n))
  first, second, dropped = [await anext(frames) for _ in range(3)]
  ping = await anext(frames)
  await frames.aclose()

  assert first.startswith('id: 1\ndata: {') and first.endswith('}\n\n')
  assert json.loads(first.split('data: ', 1)[1])['data'] == 0
  assert second.startswith('id: 2\n')
  assert dropped == 'event: dropped\ndata: {"count": 3}\n\n'
  assert ping == ': ping\n\n'
  assert feed.subscribers == []


@pytest.mark.asyncio
async def test_websocket_stream_overflow_drops_and_reports_without_closing():
  sent: list[dict[str, Any]] = []

  class Socket:
    async def send_json(self, data: dict[str, Any]):
      sent.append(data)

  feed = StreamFeed(start=lambda process, id: 1, queue_size=2)
  subscription = feed.subscribe([Selector()])
  for n in range(4):
    feed.published(update(n))
  queue: asyncio.Queue[Any] = asyncio.Queue()
  queue.put_nowait({'t': 'ping'})

  runner = asyncio.create_task(feed_socket(Socket(), queue, subscription))
  async with asyncio.timeout(2):
    while len(sent) < 4:
      await asyncio.sleep(0.005)
  runner.cancel()

  streams = [e for e in sent if e['t'] == 'stream']
  assert [e['data'] for e in streams] == [0, 1]
  assert {'t': 'ping'} in sent
  assert sent[sent.index(streams[-1]) + 1] == {'t': 'dropped', 'count': 2}


class Ticker(Process[BaseParams], name='sse-ticker'):
  """Publishes on a shown and a hidden Stream, then blocks."""

  fills = Stream[int](ui=True)
  book = Stream[int]()

  async def run(self):
    for n in range(3):
      self.book.publish(n)
      self.fills.publish(n)
    await asyncio.Event().wait()


async def body_chunks(app: Any, path: str, query: str) -> AsyncIterator[dict[str, Any]]:
  """Drive an ASGI GET by hand, yielding every message the app sends, until closed."""
  sent: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
  gone = asyncio.Event()
  requested = False

  async def receive() -> dict[str, Any]:
    nonlocal requested
    if not requested:
      requested = True
      return {'type': 'http.request', 'body': b'', 'more_body': False}
    await gone.wait()
    return {'type': 'http.disconnect'}

  scope = {
    'type': 'http',
    'asgi': {'version': '3.0'},
    'http_version': '1.1',
    'method': 'GET',
    'scheme': 'http',
    'path': path,
    'raw_path': path.encode(),
    'query_string': query.encode(),
    'root_path': '',
    'headers': [(b'host', b'test')],
    'client': ('test', 1),
    'server': ('test', 80),
  }
  call = asyncio.create_task(app(scope, receive, sent.put))
  try:
    while True:
      yield await sent.get()
  finally:
    gone.set()
    async with asyncio.timeout(2):
      await call


@pytest.mark.asyncio
async def test_sse_endpoint_streams_selected_events(tmp_path):
  runtime = Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05)
  async with Manager(runtime, Store(tmp_path / 'engine.db')).register(
    Ticker
  ) as manager:
    app = manager_api(manager)
    chunks = body_chunks(app, '/api/streams', 'task=sse-ticker/a&name=fills')
    start = await anext(chunks)
    assert await anext(chunks) == {
      'type': 'http.response.body',
      'body': b': subscribed\n\n',
      'more_body': True,
    }
    await manager.start('sse-ticker', 'a', {})
    events = []
    async with asyncio.timeout(2):
      while len(events) < 3:
        body = (await anext(chunks))['body'].decode()
        events.append(json.loads(body.split('data: ', 1)[1]))
    await chunks.aclose()
    await manager.stop('sse-ticker', 'a')

  assert start['status'] == 200
  assert (b'content-type', b'text/event-stream; charset=utf-8') in start['headers']
  assert [(e['key'], e['name'], e['data']) for e in events] == [
    ('sse-ticker/a', 'fills', 0),
    ('sse-ticker/a', 'fills', 1),
    ('sse-ticker/a', 'fills', 2),
  ]
