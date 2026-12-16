"""The sim panel's HTTP routes and websocket, mounted at `/api/sim` only by `tn engine sim`."""

from collections.abc import Iterator
from contextlib import contextmanager
import asyncio
import time

import pydantic
from typing_extensions import Annotated
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic_core import to_jsonable_python

from .config import ChecksConfig
from .feed import (
  ChecksData,
  EventData,
  EventType,
  SimChecksEvent,
  SimEventsEvent,
  SimFeedEvent,
  SimSnapshot,
  SimStateEvent,
)
from .panel import NotRunning, SimPanel
from .wire import (
  AddFaultReq,
  AssetData,
  BookReq,
  CrowdData,
  CrowdReq,
  FaultData,
  KillReq,
  MarketData,
  MidReq,
  SetMid,
  VolatilityReq,
)

STATE_INTERVAL = 0.25
"""Seconds between `sim_state` messages, and between checks for new events"""
MAX_EVENTS = 2000
"""Largest `limit` of `GET /api/sim/events`"""


@contextmanager
def panel_errors() -> Iterator[None]:
  """Map panel errors to HTTP errors: unknown names 404, a task not running 409, invalid input 422."""
  try:
    yield
  except KeyError as exc:
    raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
  except NotRunning as exc:
    raise HTTPException(status_code=409, detail=str(exc)) from exc
  except pydantic.ValidationError as exc:
    detail = exc.errors(include_url=False, include_context=False)
    raise HTTPException(status_code=422, detail=detail) from exc
  except ValueError as exc:
    raise HTTPException(status_code=422, detail=str(exc)) from exc


def sim_router(panel: SimPanel) -> APIRouter:
  """The `/api/sim` routes over `panel`; `manager_api(..., sim=...)` mounts them.

  Mutating routes take `?actor=` (default `api`), as the task controls do. Every
  route is `async`, so it runs on the event loop that owns the venue: a plain `def`
  route runs in a worker thread, where a fill's delayed delivery cannot schedule its task.
  """
  router = APIRouter()

  @router.get('', response_model=SimSnapshot)
  async def get_sim() -> SimSnapshot:
    return panel.snapshot()

  @router.websocket('/ws')
  async def sim_feed(ws: WebSocket):
    await ws.accept()
    closed = asyncio.create_task(disconnected(ws), name='sim:ws:receive')
    try:
      await feed(ws, panel, closed)
    except (WebSocketDisconnect, RuntimeError, OSError):
      pass
    finally:
      closed.cancel()

  @router.get('/events', response_model=list[EventData])
  async def get_events(
    after: int | None = None,
    before: int | None = None,
    limit: int = 500,
    market: str | None = None,
    types: Annotated[list[EventType] | None, Query(alias='type')] = None,
  ) -> list[EventData]:
    if not 1 <= limit <= MAX_EVENTS:
      detail = f'limit must be between 1 and {MAX_EVENTS}.'
      raise HTTPException(status_code=400, detail=detail)
    return panel.events(
      after=after, before=before, limit=limit, market=market, types=types
    )

  @router.post('/assets/{asset}/mid', response_model=AssetData)
  async def post_mid(asset: str, req: MidReq, actor: str = 'api') -> AssetData:
    with panel_errors():
      if isinstance(req, SetMid):
        return panel.set_mid(asset, req.mid, actor=actor)
      else:
        return panel.move_mid(asset, req.move, actor=actor)

  @router.put('/assets/{asset}/volatility', response_model=AssetData)
  async def put_volatility(
    asset: str, req: VolatilityReq, actor: str = 'api'
  ) -> AssetData:
    with panel_errors():
      return panel.set_volatility(asset, req.volatility, actor=actor)

  @router.patch('/markets/{market}', response_model=MarketData)
  async def patch_market(market: str, req: BookReq, actor: str = 'api') -> MarketData:
    with panel_errors():
      return panel.set_book(market, req.model_dump(exclude_none=True), actor=actor)

  @router.put('/crowd', response_model=CrowdData)
  async def put_crowd(req: CrowdReq, actor: str = 'api') -> CrowdData:
    return panel.pause(req.paused, actor=actor)

  @router.post('/crowd/regenerate', status_code=204)
  async def regenerate(actor: str = 'api'):
    panel.regenerate(actor=actor)

  @router.get('/faults', response_model=list[FaultData])
  async def get_faults() -> list[FaultData]:
    return panel.faults()

  @router.post('/faults', response_model=FaultData, status_code=201)
  async def post_fault(req: AddFaultReq, actor: str = 'api') -> FaultData:
    with panel_errors():
      return panel.add_fault(req.fault, label=req.label, actor=actor)

  @router.delete('/faults/{id}', status_code=204)
  async def delete_fault(id: int, actor: str = 'api'):
    panel.remove_fault(id, actor=actor)

  @router.delete('/faults', status_code=204)
  async def delete_faults(actor: str = 'api'):
    panel.clear_faults(actor=actor)

  @router.get('/checks', response_model=ChecksData)
  async def get_checks() -> ChecksData:
    return panel.checks()

  @router.post('/checks/reset', response_model=ChecksData)
  async def reset_checks(
    req: ChecksConfig | None = None, actor: str = 'api'
  ) -> ChecksData:
    with panel_errors():
      return await panel.reset(req, actor=actor)

  @router.post('/tasks/{process}/{id}/kill', status_code=204)
  async def kill_task(
    process: str, id: str, req: KillReq | None = None, actor: str = 'api'
  ):
    restart = True if req is None else req.restart
    with panel_errors():
      await panel.kill(process, id, restart=restart, actor=actor)

  return router


async def disconnected(ws: WebSocket):
  """Read the websocket until the client leaves (it sends nothing else)."""
  while (await ws.receive())['type'] != 'websocket.disconnect':
    pass


async def feed(ws: WebSocket, panel: SimPanel, closed: 'asyncio.Task[None]'):
  """Send the snapshot, then the state, new events and checks until the client leaves.

  The state goes out every `STATE_INTERVAL`, so the connection is never idle
  long enough to need the main feed's ping.
  """

  async def send(event: SimFeedEvent):
    await ws.send_json(to_jsonable_python(event))

  snapshot = panel.snapshot()
  await send(snapshot)
  last, checked = snapshot['last_seq'], time.monotonic()
  while not closed.done():
    await asyncio.wait({closed}, timeout=STATE_INTERVAL)
    if not closed.done():
      now = time.monotonic()
      await send(SimStateEvent(t='sim_state', state=panel.state()))
      events, skipped = panel.batch(last)
      if events:
        last = events[-1]['seq']
        await send(SimEventsEvent(t='sim_events', events=events, skipped=skipped))
      if now - checked >= panel.invariants.config.interval:
        checked = now
        await send(SimChecksEvent(t='sim_checks', checks=panel.checks()))
