"""Engine stacks API client: plan, apply, pause, resume and delete named groups of tasks."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import pydantic
from typed_core import HttpClient
from typing_extensions import Any, Literal

from tribulnation.engine.manager.stack_wire import (
  BatchResponse,
  PlanResponse,
  StackKind,
  StackReq,
)
from tribulnation.engine.stacks.model import (
  AuditEntry,
  DesiredTask,
  Plan,
  StackSpec,
  StackState,
)

PLAN_TIMEOUT = 60.0
"""Seconds a plan may take."""
APPLY_TIMEOUT = 900.0
"""Seconds an apply may take: stops with their cleanup, and every start layer."""

stack_adapter = pydantic.TypeAdapter(StackState)
stacks_adapter = pydantic.TypeAdapter(list[StackState])
plan_adapter = pydantic.TypeAdapter(PlanResponse)
audit_adapter = pydantic.TypeAdapter(list[AuditEntry])
kinds_adapter = pydantic.TypeAdapter(list[StackKind])
batch_adapter = pydantic.TypeAdapter(BatchResponse)


class PlanConflict(Exception):
  """A confirmed plan was rejected (409): it changed, or an error blocks it."""

  def __init__(self, response: PlanResponse, reason: str, message: str):
    self.response = response
    """The plan as it is now."""
    self.reason = reason
    """`changed` or `blocked`."""
    super().__init__(message)


class BatchConflict(Exception):
  """A confirmed `pause --all` or `resume --all` changed since it was planned (409)."""

  def __init__(self, batch: BatchResponse, message: str):
    self.batch = batch
    """The batch as it is now."""
    super().__init__(message)


class ClassStacksUnsupported(Exception):
  """The engine predates stack classes (0.13.0), or its OpenAPI schema can't be
  read: it might read `kind` and `params` as an empty task list, and plan
  stopping every task."""


@dataclass(frozen=True)
class StackPlan:
  """A stack request and the plan the engine returned for it; `StackClient.apply` applies it."""

  name: str
  request: StackReq
  """The body sent: `tasks`, or `kind` and `params`, with owner, labels and description."""
  plan: Plan
  """The plan: token, steps, errors and warnings."""


@dataclass
class StackClient:
  """Programmatic access to the engine's stacks API.

  Every write is plan-then-confirm: `plan` a stack, then `apply` that plan;
  or call the other writes without `confirm` to get the plan, then again with
  its `token`. Actions are attributed to `actor`.
  """

  url: str
  """Engine HTTP base URL, e.g. `http://localhost:3121`."""
  http: HttpClient
  actor: str = 'api'
  class_stacks: bool | None = field(default=None, repr=False)
  """Whether the engine takes `kind` and `params`; read from its OpenAPI schema on first use."""

  async def __aenter__(self):
    await self.http.__aenter__()
    return self

  async def __aexit__(self, exc_type, exc_value, traceback):
    await self.http.__aexit__(exc_type, exc_value, traceback)

  async def get(self, name: str) -> StackState:
    """A stack with its status, drift and live tasks."""
    r = await self.http.request('GET', f'{self.url}/api/stacks/{name}')
    r.raise_for_status()
    return stack_adapter.validate_json(r.text)

  async def audit(self, name: str, *, limit: int = 50) -> list[AuditEntry]:
    """A stack's newest audit entries, newest first."""
    r = await self.http.request(
      'GET', f'{self.url}/api/stacks/{name}/audit', params={'limit': limit}
    )
    r.raise_for_status()
    return audit_adapter.validate_json(r.text)

  async def kinds(self) -> list[StackKind]:
    """The engine's registered stack kinds: name, docstring and params schema.

    Raises:
      ClassStacksUnsupported: if the engine has no `/api/stack-kinds` (older than 0.13.0).
    """
    r = await self.http.request('GET', f'{self.url}/api/stack-kinds')
    if r.status_code == 404:
      raise ClassStacksUnsupported(
        f'The engine at {self.url} has no stack kinds: class stacks need engine '
        '0.13.0 or newer.'
      )
    r.raise_for_status()
    return kinds_adapter.validate_json(r.text)

  async def plan(
    self,
    name: str,
    *,
    kind: str | None = None,
    params: Mapping[str, Any] | None = None,
    tasks: Sequence[DesiredTask] | None = None,
    owner: str | None = None,
    labels: Mapping[str, str] | None = None,
    description: str | None = None,
  ) -> StackPlan:
    """Plan a stack, a class stack's `kind` and `params` or a plain stack's
    `tasks`; changes nothing. `apply` applies the plan.

    Raises:
      pydantic.ValidationError: if `kind` comes without `params`, or with `tasks`.
      ClassStacksUnsupported: with `kind`, if the engine predates stack classes.
    """
    request = StackReq(
      tasks=list(tasks or ()),
      kind=kind,
      params=None if params is None else dict(params),
      owner=owner,
      labels=dict(labels or {}),
      description=description,
    )
    response = await self.request(name, request, confirm=None)
    return StackPlan(name, request, response['plan'])

  async def apply(self, plan: StackPlan) -> PlanResponse:
    """Apply a plan: send its request again with its token.

    Raises:
      PlanConflict: if the plan is blocked (refused before sending), or the
        engine's plan changed or is blocked now.
    """
    if plan.plan.blocked:
      ids = ', '.join(f.id for f in plan.plan.errors)
      raise PlanConflict(
        PlanResponse(plan=plan.plan), 'blocked', f'The plan is blocked: {ids}.'
      )
    return await self.request(plan.name, plan.request, confirm=plan.plan.token)

  async def put(
    self,
    spec: StackSpec,
    *,
    confirm: str | None = None,
  ) -> PlanResponse:
    """Plan a stack, or with `confirm`, apply the plan with that token; a spec
    with a `kind` is sent as its kind and params.

    Raises:
      PlanConflict: if the confirmed plan changed or is blocked.
      ClassStacksUnsupported: for a class stack, if the engine predates stack classes.
    """
    return await self.request(spec.name, StackReq.of(spec), confirm=confirm)

  async def request(
    self, name: str, request: StackReq, *, confirm: str | None
  ) -> PlanResponse:
    """`PUT` a stack request; `kind` and `params` only to an engine that takes them."""
    if request.kind is not None:
      await self.require_class_stacks()
    body = request.model_dump(
      mode='json', exclude={'kind', 'params'} if request.kind is None else {'tasks'}
    )
    return await self.send('PUT', name, '', body, confirm=confirm)

  async def require_class_stacks(self):
    """Check the engine takes `kind` and `params` (its OpenAPI `StackReq` has `kind`).

    Only a definite answer is kept: a schema, or a 404 (no OpenAPI, so no kinds).

    Raises:
      ClassStacksUnsupported: if it doesn't, or its schema isn't JSON.
      httpx.HTTPStatusError: if the schema request fails otherwise.
    """
    if self.class_stacks is None:
      r = await self.http.request('GET', f'{self.url}/openapi.json')
      if r.status_code == 404:
        self.class_stacks = False
      else:
        r.raise_for_status()
        try:
          schemas = r.json().get('components', {}).get('schemas', {})
        except ValueError as exc:
          raise ClassStacksUnsupported(
            f'The engine at {self.url} returned an OpenAPI schema that is not JSON: '
            'cannot tell whether it takes stack kinds and params.'
          ) from exc
        self.class_stacks = 'kind' in schemas.get('StackReq', {}).get('properties', {})
    if not self.class_stacks:
      raise ClassStacksUnsupported(
        f'The engine at {self.url} does not take stack kinds and params: '
        'class stacks need engine 0.13.0 or newer.'
      )

  async def resume(self, name: str, *, confirm: str | None = None) -> PlanResponse:
    """Plan re-applying a stack, or with `confirm`, apply it.

    Raises:
      PlanConflict: if the confirmed plan changed or is blocked.
    """
    return await self.send('POST', name, '/resume', None, confirm=confirm)

  async def delete(
    self,
    name: str,
    *,
    confirm: str | None = None,
    release: bool = False,
  ) -> PlanResponse:
    """Plan removing a stack (stopping its tasks unless `release`), or with `confirm`, do it.

    Raises:
      PlanConflict: if the confirmed plan changed or is blocked.
    """
    return await self.send('DELETE', name, '', None, confirm=confirm, release=release)

  async def pause(self, name: str, *, confirm: str | None = None) -> PlanResponse:
    """Plan pausing a stack (stopping every task of it), or with `confirm`, do it.

    Raises:
      PlanConflict: if the confirmed plan changed or is blocked.
    """
    return await self.send('POST', name, '/pause', None, confirm=confirm)

  async def pause_all(self) -> BatchResponse:
    """Plan pausing every stack that isn't paused, dependents first (`apply_all` does it)."""
    return await self.every('pause', None)

  async def resume_all(self) -> BatchResponse:
    """Plan resuming the stacks `pause --all` paused, the last paused first (`apply_all` does it)."""
    return await self.every('resume', None)

  async def apply_all(self, batch: BatchResponse) -> BatchResponse:
    """Apply a planned `pause_all` or `resume_all` with its token; `results` say
    what each stack did.

    Raises:
      BatchConflict: if the batch changed since it was planned.
    """
    return await self.every(batch['action'], batch)

  async def every(
    self, action: Literal['pause', 'resume'], batch: BatchResponse | None
  ) -> BatchResponse:
    """Plan `pause-all` or `resume-all`, or with a planned `batch`, confirm it."""
    confirm = None if batch is None else batch['token']
    stacks = 1 if batch is None else max(len(batch['plans']), 1)
    # Each stack's pause or resume may take an apply's time; planning them
    # all, a plan's time each, and the stacks aren't known before the plan.
    text = await self.call(
      'POST',
      f'{action}-all',
      None,
      {},
      confirm=confirm,
      timeout=APPLY_TIMEOUT * stacks,
      plan_timeout=APPLY_TIMEOUT,
    )
    return batch_adapter.validate_json(text)

  async def send(
    self,
    method: str,
    name: str,
    path: str,
    body: dict[str, object] | None,
    *,
    confirm: str | None,
    release: bool | None = None,
  ) -> PlanResponse:
    """One plan-or-apply request; a 409 becomes `PlanConflict`."""
    params: dict[str, str] = {}
    if release:
      params['release'] = 'true'
    text = await self.call(
      method, f'{name}{path}', body, params, confirm=confirm, timeout=APPLY_TIMEOUT
    )
    return plan_adapter.validate_json(text)

  async def call(
    self,
    method: str,
    path: str,
    body: dict[str, object] | None,
    params: dict[str, str],
    *,
    confirm: str | None,
    timeout: float,
    plan_timeout: float = PLAN_TIMEOUT,
  ) -> str:
    """One request under `/api/stacks/`, the response's body; `timeout` is for
    a confirmed one, `plan_timeout` for a plan. A 409 becomes `PlanConflict`
    or `BatchConflict`."""
    head = {'actor': self.actor} | ({} if confirm is None else {'confirm': confirm})
    # Applying waits for every start layer to run, well past httpx's 5 s default.
    r = await self.http.request(
      method,
      f'{self.url}/api/stacks/{path}',
      json=body,
      params=head | params,
      timeout=timeout if confirm is not None else plan_timeout,
    )
    if r.status_code == 409:
      detail = r.json()['detail']
      if isinstance(detail, dict) and 'plan' in detail:
        response = plan_adapter.validate_python({'plan': detail['plan']})
        raise PlanConflict(response, detail['reason'], detail['message'])
      if isinstance(detail, dict) and 'batch' in detail:
        batch = batch_adapter.validate_python(detail['batch'])
        raise BatchConflict(batch, detail['message'])
    r.raise_for_status()
    return r.text

  # Last: from here on, `list` in the class body is this method.
  async def list(self) -> list[StackState]:
    """Every stack."""
    r = await self.http.request('GET', f'{self.url}/api/stacks')
    r.raise_for_status()
    return stacks_adapter.validate_json(r.text)
