"""Stack routes: list, show, plan and apply, pause, resume (one stack or all), delete, audit, the
registered stack kinds; and their feed events.

Every write is two calls: without `confirm` a route returns the plan and
changes nothing; with the plan's token as `confirm` it re-plans and applies,
or answers 409 with the new plan if anything changed or an error blocks it.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing_extensions import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic_core import to_jsonable_python

from tribulnation.engine.analysis.source import doc_of
from tribulnation.engine.stacks.model import AuditEntry, StackState
from tribulnation.engine.stacks.planning import PlanRejected

from .stacks import BatchChanged, Stacks
from .stack_wire import (
  BatchResponse,
  PlanResponse,
  StackEvent,
  StackKind,
  StackRemovedEvent,
  StackReq,
  StacksEvent,
)
from .wire import Event

Confirm = Annotated[
  str | None, Query(description='Token of the plan being confirmed; omit to only plan.')
]


@contextmanager
def stack_errors() -> Iterator[None]:
  """Map stack errors to HTTP errors: a rejected plan is a 409 carrying the new
  plan, a changed batch one carrying the new batch."""
  try:
    yield
  except BatchChanged as exc:
    detail = {'message': str(exc), 'batch': to_jsonable_python(exc.batch)}
    raise HTTPException(status_code=409, detail=detail) from exc
  except PlanRejected as exc:
    detail = {
      'message': str(exc),
      'reason': exc.reason,
      'plan': to_jsonable_python(exc.plan),
    }
    raise HTTPException(status_code=409, detail=detail) from exc
  except KeyError as exc:
    raise HTTPException(status_code=404, detail=exc.args[0]) from exc
  except ValueError as exc:
    raise HTTPException(status_code=422, detail=str(exc)) from exc


def stacks_event(stacks: Stacks) -> StacksEvent:
  """Every stack, for a new websocket subscriber."""
  return StacksEvent(t='stacks', data=stacks.all())


def stack_kinds(stacks: Stacks) -> list[StackKind]:
  """The registered stack kinds, by name."""
  return [
    StackKind(
      kind=kind,
      doc=doc_of(cls),
      schema=cls.kind_schema(),
    )
    for kind, cls in sorted(stacks.kinds.items())
  ]


def stack_router(stacks: Stacks, publish: Callable[[Event], None]) -> APIRouter:
  """The `/stacks` and `/stack-kinds` routes, and stack events published to the feed.

  Args:
    stacks: The manager's stacks.
    publish: Sends an event to every websocket subscriber.
  """
  router = APIRouter()

  def changed(state: StackState):
    """Publish a changed stack."""
    publish(StackEvent(t='stack', data=state))

  def removed(name: str):
    """Publish a deleted stack."""
    publish(StackRemovedEvent(t='stack_removed', name=name))

  stacks.handlers.append(changed)
  stacks.removed_handlers.append(removed)

  @router.get('/stacks', response_model=list[StackState])
  def list_stacks() -> list[StackState]:
    return stacks.all()

  async def every(
    action: Literal['pause', 'resume'], confirm: str | None, actor: str
  ) -> BatchResponse:
    """Plan pausing or resuming every stack, or with `confirm`, do it; 409 if it changed."""
    with stack_errors():
      if confirm is None:
        return await stacks.batch(action)
      return await stacks.apply_all(action, actor=actor, confirm=confirm)

  @router.post('/stacks/pause-all', response_model=BatchResponse)
  async def pause_all(confirm: Confirm = None, actor: str = 'api') -> BatchResponse:
    """Plan pausing every stack that isn't paused, dependents first; or with `confirm`, do it."""
    return await every('pause', confirm, actor)

  @router.post('/stacks/resume-all', response_model=BatchResponse)
  async def resume_all(confirm: Confirm = None, actor: str = 'api') -> BatchResponse:
    """Plan resuming what `pause-all` paused, the last paused first; or with `confirm`, do it."""
    return await every('resume', confirm, actor)

  @router.get('/stacks/{name}', response_model=StackState)
  def get_stack(name: str) -> StackState:
    with stack_errors():
      return stacks.get(name)

  @router.get('/stacks/{name}/audit', response_model=list[AuditEntry])
  async def get_audit(name: str, limit: int = 50) -> list[AuditEntry]:
    return await stacks.audit(name, limit=max(1, min(limit, 500)))

  @router.put('/stacks/{name}', response_model=PlanResponse)
  async def put_stack(
    name: str,
    req: StackReq,
    confirm: Confirm = None,
    actor: str = 'api',
  ) -> PlanResponse:
    """Plan a stack, its `tasks` or its `kind` and `params`, or with `confirm`, apply it."""
    spec = req.spec(name)
    with stack_errors():
      if confirm is None:
        return PlanResponse(plan=(await stacks.plan(spec))[0])
      plan, result = await stacks.apply(spec, actor=actor, confirm=confirm)
      return PlanResponse(plan=plan, result=result, stack=stacks.get(name))

  @router.post('/stacks/{name}/pause', response_model=PlanResponse)
  async def pause_stack(
    name: str, confirm: Confirm = None, actor: str = 'api'
  ) -> PlanResponse:
    """Plan stopping every task of the stack, or with `confirm`, do it."""
    with stack_errors():
      spec = stacks.get(name).spec
      if confirm is None:
        plan, _ = await stacks.plan(spec, pause=True)
        return PlanResponse(plan=plan)
      plan, result = await stacks.pause(name, actor=actor, confirm=confirm)
      return PlanResponse(plan=plan, result=result, stack=stacks.get(name))

  @router.post('/stacks/{name}/resume', response_model=PlanResponse)
  async def resume_stack(
    name: str, confirm: Confirm = None, actor: str = 'api'
  ) -> PlanResponse:
    with stack_errors():
      spec = stacks.get(name).spec
      if confirm is None:
        return PlanResponse(plan=(await stacks.plan(spec))[0])
      plan, result = await stacks.apply(
        spec, actor=actor, confirm=confirm, action='resume'
      )
      return PlanResponse(plan=plan, result=result, stack=stacks.get(name))

  @router.delete('/stacks/{name}', response_model=PlanResponse)
  async def delete_stack(
    name: str, confirm: Confirm = None, release: bool = False, actor: str = 'api'
  ) -> PlanResponse:
    with stack_errors():
      spec = stacks.get(name).spec
      if confirm is None:
        plan, _ = await stacks.plan(spec, delete=True, release=release)
        return PlanResponse(plan=plan)
      plan, result = await stacks.delete(
        name, actor=actor, confirm=confirm, release=release
      )
      response = PlanResponse(plan=plan, result=result)
      if name in stacks.states:
        response['stack'] = stacks.get(name)
      return response

  @router.get('/stack-kinds', response_model=list[StackKind])
  def get_stack_kinds() -> list[StackKind]:
    """Every registered stack kind: its name, docstring and params schema."""
    return stack_kinds(stacks)

  return router
