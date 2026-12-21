"""`SimSession`: generations over one venue, the module purge, the down app, retired websockets and mounts."""

from typing_extensions import Any, AsyncIterator
from pathlib import Path
import asyncio
import json
import sys

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.catalogue import Catalogue
from tribulnation.engine.sim.events import Controlled
from tribulnation.engine.sim.session import SimSession

TICKER = '''"""A toy process for the session tests."""

import asyncio

from tribulnation.engine import BaseParams, Process, State

VERSION = {version}


class Ticker(Process[BaseParams]):
  """Counts ticks."""

  ticks = State[int](0)

  async def run(self):
    while True:
      self.ticks.set(self.ticks() + 1)
      await asyncio.sleep(0.05)
'''

LINGERING = '''"""Toy processes that outlast a generation's stop."""

import asyncio

from tribulnation.engine import BaseParams, Handle, Process, StopReason

from .ticker import Ticker


class Stubborn(Process[BaseParams]):
  """Swallows cancellation for a second, past its `stop_timeout`."""

  stop_timeout = 0.2

  async def run(self):
    loop = asyncio.get_running_loop()
    until = None
    while until is None or loop.time() < until:
      try:
        await asyncio.sleep(0.05)
      except asyncio.CancelledError:
        until = until or loop.time() + 1.0


class Slow(Process[BaseParams]):
  """Requires the ticker and takes a second to shut down."""

  @Handle.require(Ticker)
  def ticker(self) -> str:
    return 't'

  async def run(self):
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    await asyncio.sleep(1.0)
'''

CONFIG = """[engine]
processes = ["toy.ticker:Ticker"{processes}]

[daemon]
db = "engine.db"

[[tasks]]
process = "ticker"
id = "t"
{tasks}
[sim]
seed = 1
tick = 0.05

[sim.assets.BTC]
price = "60000"
volatility = "{volatility}"

[sim.accounts.a.markets.BTC]
asset = "BTC"
"""


def write(
  root: Path, *, version: object = 1, volatility: str = '0', lingering: str = ''
):
  """The toy modules and the config, with a task `s` of `lingering`'s process (`Stubborn` or `Slow`) when given."""
  (root / 'toy' / 'ticker.py').write_text(TICKER.format(version=version))
  (root / 'toy' / 'lingering.py').write_text(LINGERING)
  task = f'\n[[tasks]]\nprocess = "{lingering.lower()}"\nid = "s"\n'
  text = CONFIG.format(
    volatility=volatility,
    processes=f', "toy.lingering:{lingering}"' if lingering else '',
    tasks=task if lingering else '',
  )
  (root / 'engine.sim.toml').write_text(text)


@pytest_asyncio.fixture
async def session(tmp_path: Path) -> AsyncIterator[SimSession]:
  """A started session over the toy config, stopped and unimported afterwards."""
  root = tmp_path / 'project'
  (root / 'toy').mkdir(parents=True)
  write(root)
  s = SimSession(root / 'engine.sim.toml')
  await s.open()
  try:
    await s.start()
    yield s
  finally:
    await s.stop()
    await s.close()
    if str(root) in sys.path:
      sys.path.remove(str(root))


@pytest.mark.parametrize(
  ('name', 'db'),
  [
    ('engine.sim.toml', 'engine.sim.db'),
    ('engine.toml', 'engine.sim.db'),
    ('btc.sim.toml', 'btc.sim.db'),
  ],
)
@pytest.mark.asyncio
async def test_the_sim_keeps_its_own_db_beside_its_config(
  tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, db: str
):
  """`[daemon] db = "engine.db"` is ignored: a live manager's `engine.db` there is never opened."""
  (tmp_path / 'toy').mkdir()
  write(tmp_path)
  config = (tmp_path / 'engine.sim.toml').rename(tmp_path / name)
  monkeypatch.chdir(tmp_path)
  monkeypatch.syspath_prepend(tmp_path)
  s = SimSession(config)
  await s.open()
  try:
    await s.start()
    await s.stop()
  finally:
    await s.close()
  assert (tmp_path / db).exists()
  assert not (tmp_path / 'engine.db').exists()


class Socket:
  """A websocket connection driven straight through the ASGI app."""

  def __init__(self, app: Any, path: str):
    self.incoming: asyncio.Queue[dict] = asyncio.Queue()
    self.sent: list[dict] = []
    scope = {
      'type': 'websocket',
      'path': path,
      'raw_path': path.encode(),
      'root_path': '',
      'query_string': b'',
      'headers': [],
      'subprotocols': [],
      'scheme': 'ws',
      'server': ('test', 80),
      'client': ('test', 1),
      'asgi': {'version': '3.0'},
    }
    self.incoming.put_nowait({'type': 'websocket.connect'})
    self.task = asyncio.create_task(app(scope, self.incoming.get, self.receive))

  async def receive(self, message: dict):
    self.sent.append(message)

  async def until(self, count: int):
    """Until the app sent `count` messages."""
    async with asyncio.timeout(5):
      while len(self.sent) < count:
        await asyncio.sleep(0.01)

  def texts(self) -> list[Any]:
    """The JSON of the text frames sent."""
    return [json.loads(m['text']) for m in self.sent if m.get('text')]


async def get(session: SimSession, path: str) -> Any:
  """GET through the session's dispatcher: status and JSON."""
  async with AsyncClient(
    transport=ASGITransport(app=session), base_url='http://t'
  ) as c:
    response = await c.get(path)
    return response.status_code, response.json()


@pytest.mark.asyncio
async def test_a_restart_runs_the_edited_module_over_the_same_venue(
  session: SimSession,
):
  assert (session.number, session.running) == (1, True)
  status, health = await get(session, '/api/health')
  assert (status, health['sim'], health['processes']) == (200, True, ['ticker'])
  assert session.current is not None
  old = session.current.runtime.process('ticker')
  venue = session.venue
  write(session.root, version=2)
  stopped: list[tuple[int, list[str]]] = []
  data = await session.restart(
    changed=['Ticker'], stopped=lambda n, left: stopped.append((n, left))
  )
  assert stopped == [(1, [])]
  assert (data['generation'], data['venue'], data['tasks']) == (2, 'kept', 1)
  assert data['abandoned'] == []
  assert data['purged'] >= 2 and data['changed'] == ['Ticker']
  assert session.venue is venue
  new = session.current.runtime.process('ticker')
  assert new is not old
  assert sys.modules['toy.ticker'].VERSION == 2
  assert venue is not None
  [control] = [e for e in venue.events if isinstance(e, Controlled)]
  assert (control.action, control.actor) == ('apply', 'editor')
  assert control.detail == 'apply: generation 2, 1 processes changed, venue kept'


@pytest.mark.asyncio
async def test_the_venue_is_rebuilt_when_sim_changes_or_on_request(session: SimSession):
  venue = session.venue
  write(session.root, volatility='0.001')
  assert (await session.restart())['venue'] == 'rebuilt'
  assert session.venue is not venue and venue is not None and venue.clock is not None
  assert venue.clock.done()
  rebuilt = session.venue
  assert (await session.restart())['venue'] == 'kept'
  assert (await session.restart(fresh_venue=True))['venue'] == 'rebuilt'
  assert session.venue is not rebuilt


@pytest.mark.asyncio
async def test_a_failed_start_leaves_the_down_app(session: SimSession):
  feed = Socket(session, '/api/ws')
  await feed.until(2)
  write(session.root, version='(')
  with pytest.raises(SyntaxError):
    await session.restart()
  assert (session.running, session.number) == (False, 1)
  assert feed.sent[-1] == {
    'type': 'websocket.close',
    'code': 1012,
    'reason': 'sim restarting',
  }
  status, health = await get(session, '/api/health')
  assert (status, health) == (
    200,
    {'status': 'ok', 'processes': [], 'tasks': 0, 'reapply': 'off', 'sim': True},
  )
  assert (await get(session, '/api/tasks'))[0] == 503
  assert (await get(session, '/api/sim'))[0] == 503
  down = Socket(session, '/api/ws')
  await down.until(2)
  [snapshot] = down.texts()
  assert (snapshot['t'], snapshot['tasks'], snapshot['health']['sim']) == (
    'snapshot',
    [],
    True,
  )
  sim_feed = Socket(session, '/api/sim/ws')
  await sim_feed.until(2)
  assert sim_feed.sent[-1]['code'] == 1013
  write(session.root, version=3)
  assert (await session.restart())['generation'] == 2
  await down.until(3)
  assert down.sent[-1]['code'] == 1012
  assert (await get(session, '/api/health'))[1]['processes'] == ['ticker']


@pytest.mark.asyncio
async def test_mounts_serve_before_and_across_generations(session: SimSession):
  calls: list[str] = []

  async def mounted(scope: Any, receive: Any, send: Any):
    calls.append(scope['path'])
    await send({'type': 'http.response.start', 'status': 200, 'headers': []})
    await send({'type': 'http.response.body', 'body': b'{}'})

  session.mounts['/api/editor'] = mounted
  await get(session, '/api/editor')
  await get(session, '/api/editor/tree')
  await get(session, '/api/editors')
  assert calls == ['/api/editor', '/api/editor/tree']
  await session.stop()
  await get(session, '/api/editor/status')
  assert calls[-1] == '/api/editor/status'
  assert 'toy.ticker' not in sys.modules


@pytest.mark.asyncio
async def test_the_market_picker_lists_the_current_sim_markets_offline(
  session: SimSession, monkeypatch: pytest.MonkeyPatch
):
  def offline(**kwargs: Any) -> Catalogue:
    raise OSError('no route to host')

  monkeypatch.setattr(Catalogue, 'load', staticmethod(offline))
  status, accounts = await get(session, '/api/markets')
  assert status == 200
  assert [(a['id'], a['name']) for a in accounts] == [('a', 'Simulator')]
  status, listing = await get(session, '/api/markets/a')
  assert status == 200
  assert listing['exchanges'] == [
    {
      'id': 'perp',
      'kind': 'perp',
      'markets': [{'id': 'BTC', 'base': 'BTC', 'quote': 'USDC', 'multiplier': '1'}],
    }
  ]
  assert (await get(session, '/api/markets/nope'))[0] == 404
  status, asset = await get(session, '/api/assets/BTC')
  assert status == 200
  assert (asset['id'], asset['accounts']) == ('BTC', ['a'])

  config = session.root / 'engine.sim.toml'
  config.write_text(
    config.read_text() + '\n[sim.accounts.a.markets.BTC2]\nasset = "BTC"\n'
  )
  await session.restart()
  _, listing = await get(session, '/api/markets/a')
  assert [m['id'] for m in listing['exchanges'][0]['markets']] == ['BTC', 'BTC2']


async def lingering_restart(session: SimSession, process: str, /) -> list[str]:
  """Start a generation with a `process` task, restart without it: the keys reported still running, once they all ended."""
  write(session.root, lingering=process)
  await session.restart()
  assert session.current is not None
  runtime, venue = session.current.runtime, session.venue
  async with asyncio.timeout(5):
    while any(t.status != 'running' for t in runtime.tasks.values()):
      await asyncio.sleep(0.01)
  await asyncio.sleep(0.1)  # into the runs' bodies
  write(session.root)
  stopped: list[list[str]] = []
  data = await session.restart(stopped=lambda _, left: stopped.append(left))
  assert stopped == [data['abandoned']]
  assert (data['venue'], data['tasks']) == ('rebuilt', 1)
  assert session.venue is not venue and venue is not None and venue.clock is not None
  assert venue.clock.done()
  tasks = runtime.tasks.values()
  jobs = [
    job
    for t in tasks
    for job in [t.supervisor, None if t.attempt is None else t.attempt.run]
    if job is not None
  ]
  async with asyncio.timeout(5):
    await asyncio.gather(*jobs, return_exceptions=True)
  assert all(not t.active for t in tasks)
  return data['abandoned']


@pytest.mark.asyncio
async def test_an_abandoned_run_gets_a_rebuilt_venue(session: SimSession):
  assert await lingering_restart(session, 'Stubborn') == ['stubborn/s']


@pytest.mark.asyncio
async def test_a_stop_cut_off_by_the_deadline_stops_the_rest_and_rebuilds(
  session: SimSession, monkeypatch: pytest.MonkeyPatch
):
  monkeypatch.setattr('tribulnation.engine.sim.session.STOP_DEADLINE', 0.2)
  # The ticker's layer was never reached: it is asked to stop after the deadline.
  assert await lingering_restart(session, 'Slow') == ['ticker/t', 'slow/s']
