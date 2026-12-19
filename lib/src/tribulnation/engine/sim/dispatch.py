"""What `SimSession` routes websockets and requests through: the websocket handlers of one app, retired together, and the down app that serves while no generation runs."""

from contextlib import suppress
import asyncio

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from tribulnation.engine.manager.api import UI_DIR
from tribulnation.engine.manager.wire import HealthData, SnapshotEvent

RETIRED = 1012
"""Close code of a websocket whose generation was retired: the UI reconnects"""
PING = 25.0
"""Seconds between pings on the down app's task feed"""


class Sockets:
  """Websocket handlers of one app, retired together: each closes with `RETIRED`."""

  def __init__(self):
    self.live: set[asyncio.Future[None]] = set()
    self.retired: set[asyncio.Future[None]] = set()

  async def serve(self, app: ASGIApp, scope: Scope, receive: Receive, send: Send):
    """Run a websocket handler as a child task until it ends or is retired."""
    task = asyncio.ensure_future(app(scope, receive, send))
    self.live.add(task)
    try:
      await asyncio.wait({task})
    except asyncio.CancelledError:
      task.cancel()
      raise
    finally:
      self.live.discard(task)
    if task in self.retired:
      self.retired.discard(task)
      with suppress(Exception):
        await send({
          'type': 'websocket.close',
          'code': RETIRED,
          'reason': 'sim restarting',
        })
    elif not task.cancelled():
      task.result()

  async def retire(self):
    """Cancel every handler; each connection then closes with `RETIRED`."""
    tasks = list(self.live)
    self.retired.update(tasks)
    for task in tasks:
      task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def down_app() -> FastAPI:
  """What serves while no generation runs: health (`sim: true`), a task feed with no tasks, 503 elsewhere under `/api`, and the UI."""
  app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

  def health() -> HealthData:
    return HealthData(status='ok', processes=[], tasks=0, reapply='off', sim=True)

  @app.get('/api/health')
  def get_health() -> HealthData:
    return health()

  @app.websocket('/api/ws')
  async def ws_feed(ws: WebSocket):
    await ws.accept()
    snapshot = SnapshotEvent(
      t='snapshot', tasks=[], processes=[], health=health(), history=[]
    )
    with suppress(WebSocketDisconnect, RuntimeError):
      await ws.send_json(snapshot)
      while True:
        await asyncio.sleep(PING)
        await ws.send_json({'t': 'ping'})

  @app.websocket('/api/sim/ws')
  async def sim_feed(ws: WebSocket):
    await ws.accept()
    await ws.close(code=1013, reason='sim restarting')

  @app.api_route('/api/{path:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE'])
  def unavailable(path: str):
    raise HTTPException(status_code=503, detail='no sim generation is running')

  if UI_DIR.exists():
    app.mount('/', StaticFiles(directory=UI_DIR, html=True), name='ui')
  return app
