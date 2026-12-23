"""FastAPI app over the manager: control plane, history, logs and a live websocket feed."""

from typing_extensions import Annotated
from pathlib import Path
import asyncio
import os

from fastapi import (
  APIRouter,
  Depends,
  FastAPI,
  HTTPException,
  Query,
  WebSocket,
  WebSocketDisconnect,
)
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response
from starlette.routing import Route
from starlette.types import Scope
from pydantic_core import to_jsonable_python

from tribulnation.engine.analysis.graph import colocation_groups
from tribulnation.engine.diagnostics import memory_snapshot
from tribulnation.engine.process import ControlError, TaskInfo
from tribulnation.engine.runtime import ControlAction, Key, LogEntry
from tribulnation.engine.stacks.model import AuditEntry

from .http import control_errors, market_errors, task_targets
from .manager import Manager
from .mcp import McpEndpoint
from .metrics_api import metrics_router
from .scopes import check_scope
from .stack_api import stack_router, stacks_event
from .task_audit import Caller, TaskAuditEntry, audited, caller, entries
from .assets import SEARCH_LIMIT, AssetEntry
from .listings import MarketCatalogue
from .markets import MarketAccount, MarketListing, sdk_accounts
from .states import StateFeed
from .streams import (
  StreamFeed,
  feed_socket,
  parse_selectors,
  sse_frames,
  task_selectors,
)
from .wire import (
  AttemptData,
  ControlEvent,
  Event,
  HealthData,
  LoadProcessReq,
  LogData,
  LogEvent,
  ProcessData,
  RestartTaskReq,
  SnapshotEvent,
  StartTaskReq,
  TaskData,
  TaskEndEvent,
  TaskHistory,
  TaskUpdateEvent,
  attempt_states,
  control_data,
  log_data,
  process_data,
  task_data,
)

UI_DIR = Path(__file__).parent.parent / 'ui'


class UiFiles(StaticFiles):
  """The built dashboard. A path that is no file of it is a page of the app, so it answers `index.html`; missing API routes and build assets stay 404."""

  async def get_response(self, path: str, scope: Scope) -> Response:
    try:
      return await super().get_response(path, scope)
    except StarletteHTTPException as e:
      if e.status_code != 404 or path.split(os.sep)[0] in ('api', '_app'):
        raise
      return await super().get_response('index.html', scope)


def manager_api(
  manager: Manager,
  markets: MarketCatalogue | None = None,
  *,
  state_interval: float = 0.25,
  sim: APIRouter | None = None,
) -> FastAPI:
  """Build the HTTP API, and subscribe its websocket feed to runtime events.

  Args:
    manager: Manager whose tasks and processes the API serves.
    markets: Market listings for the market picker; by default, of `engine.toml`'s
      accounts whose connector is installed, see `sdk_accounts`.
    state_interval: Seconds between websocket updates of the same State.
    sim: The sim panel's routes (`sim.api.sim_router`), mounted at `/api/sim`;
      only `tn engine sim` passes them, and `health` then reports `sim: true`.
  """
  app = FastAPI()
  configured = {} if manager.config is None else manager.config.accounts
  listings = MarketCatalogue(sdk_accounts(configured)) if markets is None else markets
  router = APIRouter(prefix='/api', dependencies=[Depends(check_scope)])
  subscribers: dict[asyncio.Queue[Event], WebSocket] = {}

  def processes() -> list[ProcessData]:
    registered = list(manager.processes.values())
    groups = colocation_groups(registered)
    return [process_data(p, root=manager.root, groups=groups) for p in registered]

  def live(info: TaskInfo) -> TaskData:
    task = manager.runtime.tasks.get(Key(info.process, info.id))
    attempt = None if task is None else task.attempt
    return task_data(
      info,
      start=manager.recorder.attempts.start(info.process, info.id),
      states={} if attempt is None else attempt_states(attempt),
      worker=None if task is None else task.worker,
      targets=task_targets(manager.processes.get(info.process), info),
    )

  def health() -> HealthData:
    data = HealthData(
      status='ok',
      processes=sorted(manager.processes),
      tasks=len(manager.active()),
      reapply=manager.stacks.reapply_status,
    )
    if sim is not None:
      data['sim'] = True
    return data

  async def snapshot() -> SnapshotEvent:
    await manager.recorder.flush_logs()
    history = await manager.store.list_tasks()
    return SnapshotEvent(
      t='snapshot',
      tasks=[live(info) for info in manager.active()],
      processes=processes(),
      health=health(),
      history=history[:50],
    )

  def publish(event: Event):
    for queue, ws in tuple(subscribers.items()):
      try:
        queue.put_nowait(event)
      except asyncio.QueueFull:
        del subscribers[queue]
        asyncio.create_task(ws.close(code=1008))

  def on_change(info: TaskInfo, start: int):
    targets = task_targets(manager.processes.get(info.process), info)
    data = task_data(info, start=start, targets=targets)
    if info.status in ('stopped', 'error'):
      publish(TaskEndEvent(t='task_end', key=data['key'], data=data))
    else:
      publish(TaskUpdateEvent(t='task_update', data=data))

  def on_log(entry: LogEntry, start: int | None):
    key = f'{entry.process}/{entry.id}'
    publish(LogEvent(t='log', key=key, entry=log_data(entry, start=start)))

  def on_control(action: ControlAction):
    publish(ControlEvent(t='control', data=control_data(action)))

  states = StateFeed(
    publish,
    listening=lambda: bool(subscribers),
    start=manager.recorder.attempts.start,
    interval=state_interval,
  )

  # Changes and logs come through the recorder, which numbers their start.
  manager.recorder.change_handlers.append(on_change)
  manager.recorder.log_handlers.append(on_log)
  manager.runtime.events.control_handlers.append(on_control)
  manager.runtime.events.state_handlers.append(states.updated)
  streams = StreamFeed(start=manager.recorder.attempts.start)
  manager.runtime.events.stream_handlers.append(streams.published)

  @router.get('/health', response_model=HealthData)
  def get_health() -> HealthData:
    return health()

  @router.get('/debug/memory')
  async def debug_memory():
    recorder = manager.recorder
    return memory_snapshot(
      extra={
        'manager': {
          'processes': len(manager.processes),
          'runtime_tasks': len(manager.runtime.tasks),
          'ws_subscribers': len(subscribers),
          'stream_subscribers': len(streams.subscribers),
          'pending_store': recorder.writes.qsize(),
          'log_queue': recorder.log_queue.qsize(),
          'dropped_logs': recorder.dropped_logs,
        }
      },
    )

  @router.websocket('/ws')
  async def ws_feed(
    ws: WebSocket, streams_query: Annotated[str | None, Query(alias='streams')] = None
  ):
    await ws.accept()
    queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=1000)
    subscribers[queue] = ws
    selectors = None if streams_query is None else parse_selectors(streams_query)
    subscription = None if not selectors else streams.subscribe(selectors)
    try:
      await ws.send_json(to_jsonable_python(await snapshot()))
      await ws.send_json(to_jsonable_python(stacks_event(manager.stacks)))
      await feed_socket(ws, queue, subscription)
    except WebSocketDisconnect:
      pass
    finally:
      subscribers.pop(queue, None)
      if subscription is not None:
        streams.unsubscribe(subscription)

  @router.get('/streams', response_class=StreamingResponse)
  async def stream_events(
    task: Annotated[list[str] | None, Query()] = None,
    name: Annotated[list[str] | None, Query()] = None,
  ) -> StreamingResponse:
    selectors = task_selectors(task or [], name or [])
    return StreamingResponse(
      sse_frames(streams, selectors),
      media_type='text/event-stream',
      headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )

  @router.get('/processes', response_model=list[ProcessData])
  def list_processes() -> list[ProcessData]:
    return processes()

  @router.post('/processes', response_model=list[ProcessData])
  def load_process(req: LoadProcessReq) -> list[ProcessData]:
    try:
      manager.load(req.target)
    except (ImportError, OSError, ValueError, TypeError, ControlError) as exc:
      raise HTTPException(status_code=400, detail=str(exc)) from exc
    return processes()

  @router.get('/markets', response_model=list[MarketAccount])
  async def list_market_accounts() -> list[MarketAccount]:
    with market_errors():
      return await listings.list_accounts()

  @router.get('/markets/{account}', response_model=MarketListing)
  async def get_market_listing(account: str) -> MarketListing:
    if not listings.has_account(account):
      detail = f'Account {account!r} not configured.'
      raise HTTPException(status_code=404, detail=detail)
    with market_errors():
      return await listings.listing(account)

  @router.get('/assets', response_model=list[AssetEntry])
  async def list_assets(
    q: str = '', limit: Annotated[int, Query(ge=1, le=SEARCH_LIMIT)] = 20
  ) -> list[AssetEntry]:
    with market_errors():
      return await listings.search_assets(query=q, limit=limit)

  @router.get('/assets/{asset}', response_model=AssetEntry)
  async def get_asset(asset: str) -> AssetEntry:
    with market_errors():
      entry = await listings.find_asset(asset)
    if entry is None:
      raise HTTPException(status_code=404, detail=f'Asset {asset!r} not catalogued.')
    return entry

  @router.get('/tasks', response_model=list[TaskData])
  def list_tasks() -> list[TaskData]:
    return [live(info) for info in manager.active()]

  @router.get('/tasks/history', response_model=list[TaskHistory])
  async def list_task_history(status: str | None = None) -> list[TaskHistory]:
    await manager.recorder.flush_logs()
    return await manager.store.list_tasks(status=status)

  @router.get('/task/{process}/{id}', response_model=TaskData)
  async def get_task(process: str, id: str) -> TaskData:
    cls = manager.processes.get(process)
    info = None if cls is None else manager.runtime.get(cls, id)
    if info is not None:
      return live(info)
    await manager.recorder.flush_logs()
    row = await manager.store.get_task(process, id)
    if row is None:
      raise HTTPException(status_code=404, detail=f'Task {process}/{id} not found.')
    return row

  @router.get('/task/{process}/{id}/logs', response_model=list[LogData])
  async def get_task_logs(
    process: str,
    id: str,
    limit: int | None = None,
    before: int | None = None,
    after: int | None = None,
    level: str | None = None,
    start: int | None = None,
    attempt: int | None = None,
  ) -> list[LogData]:
    logs = manager.recorder.logs
    n = logs.default_limit if limit is None else min(limit, logs.max_limit)
    if n < 1:
      raise HTTPException(status_code=400, detail='limit must be greater than zero.')
    await manager.recorder.flush_logs()
    return await manager.store.get_logs(
      process,
      id,
      limit=n,
      before=before,
      after=after,
      level=level,
      start=start,
      attempt=attempt,
    )

  @router.get('/task/{process}/{id}/attempts', response_model=list[AttemptData])
  async def get_task_attempts(process: str, id: str) -> list[AttemptData]:
    await manager.recorder.flush_logs()
    return await manager.store.get_attempts(process, id)

  @router.get('/task/{process}/{id}/audit', response_model=list[TaskAuditEntry])
  async def get_task_audit(
    process: str, id: str, limit: int = 50
  ) -> list[TaskAuditEntry]:
    return await entries(manager.store, (process, id), limit=max(1, min(limit, 500)))

  @router.get('/audit', response_model=list[AuditEntry | TaskAuditEntry])
  async def get_audit(limit: int = 50) -> list[AuditEntry | TaskAuditEntry]:
    """Every stack's and task's audit entries together, newest first."""
    n = max(1, min(limit, 500))
    stacks = await manager.stacks.audit(limit=n)
    tasks = await entries(manager.store, limit=n)
    return sorted([*stacks, *tasks], key=lambda entry: entry.ts, reverse=True)[:n]

  @router.post('/task/{process}/{id}', response_model=TaskData, status_code=201)
  async def start_task(
    process: str,
    id: str,
    who: Annotated[Caller, Depends(caller)],
    req: StartTaskReq | None = None,
  ) -> TaskData:
    params = {} if req is None else req.params
    async with audited(manager.store, process, id, 'start', who, params=params):
      with control_errors():
        info = await manager.start(process, id, params, actor=who.actor)
    return live(info)

  @router.post('/task/{process}/{id}/restart', response_model=TaskData)
  async def restart_task(
    process: str,
    id: str,
    who: Annotated[Caller, Depends(caller)],
    req: RestartTaskReq | None = None,
  ) -> TaskData:
    params = None if req is None else req.params
    async with audited(manager.store, process, id, 'restart', who, params=params):
      with control_errors():
        info = await manager.restart(process, id, params, actor=who.actor)
    return live(info)

  @router.delete('/task/{process}/{id}/logs', status_code=204)
  async def clear_task_logs(process: str, id: str):
    await manager.flush_store()
    await manager.store.clear_history(process, id)

  @router.delete('/task/{process}/{id}', status_code=204)
  async def stop_task(
    process: str,
    id: str,
    who: Annotated[Caller, Depends(caller)],
    purge: bool = False,
  ):
    async with audited(
      manager.store, process, id, 'stop', who, params={'purge': purge}
    ):
      if purge and who.door is not None:
        # A purge deletes the task's logs, like `DELETE T/logs`: local callers only.
        raise HTTPException(
          status_code=403, detail='purge is not reachable through a front door.'
        )
      if process in manager.processes:
        await manager.stop(process, id, actor=who.actor)
      elif not purge:
        raise HTTPException(status_code=404, detail=f'No process named {process!r}.')
      if purge:
        await manager.flush_store()
        await manager.store.delete_task(process, id)

  router.include_router(stack_router(manager.stacks, publish))
  router.include_router(metrics_router(manager))
  if sim is not None:
    router.include_router(sim, prefix='/sim')
  app.include_router(router)
  app.router.routes.append(
    Route('/mcp', McpEndpoint(app), methods=['GET', 'POST', 'DELETE'])
  )
  if UI_DIR.exists():
    app.mount('/', UiFiles(directory=UI_DIR, html=True), name='ui')
  return app
