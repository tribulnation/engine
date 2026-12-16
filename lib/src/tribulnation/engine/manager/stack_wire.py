"""JSON wire shapes of the stack routes and their websocket events.

The stack values themselves are `stacks.model`'s dataclasses: one schema for
the API, the store and the CLI.
"""

import pydantic
from typing_extensions import Any, Literal, NotRequired, Self, TypedDict

from tribulnation.engine.stacks.model import (
  ApplyResult,
  DesiredTask,
  Plan,
  StackSpec,
  StackState,
)


def kind_or_tasks(kind: str | None, params: object, tasks: object, /):
  """Check a stack body: `kind` and `params` together, or `tasks`.

  Raises:
    ValueError: if not.
  """
  if (kind is None) != (params is None):
    raise ValueError('give kind and params together')
  if kind is not None and tasks:
    raise ValueError('give either kind and params, or tasks')


class StackReq(pydantic.BaseModel):
  """Body of `PUT /api/stacks/{name}`: the desired stack, its `tasks` or, for a
  class stack, its `kind` and `params`; unknown keys are refused."""

  model_config = pydantic.ConfigDict(extra='forbid')

  tasks: list[DesiredTask] = []
  kind: str | None = None
  """A registered stack kind; sent with `params`, and without `tasks`."""
  params: dict[str, Any] | None = None
  """The class stack's params, stored as sent."""
  owner: str | None = None
  labels: dict[str, str] = pydantic.Field(default_factory=dict)
  description: str | None = None

  @pydantic.model_validator(mode='after')
  def either(self) -> Self:
    """`kind` and `params` together, or `tasks`."""
    kind_or_tasks(self.kind, self.params, self.tasks)
    return self

  @classmethod
  def of(cls, spec: StackSpec, /) -> 'StackReq':
    """The request for a spec: a class stack's `kind` and `params` (not the
    tasks it expanded to), or a plain stack's `tasks`."""
    return cls(
      tasks=[] if spec.kind is not None else list(spec.tasks),
      kind=spec.kind,
      params=spec.params,
      owner=spec.owner,
      labels=dict(spec.labels),
      description=spec.description,
    )

  def spec(self, name: str, /) -> StackSpec:
    """The stack spec this request asks for, named `name`."""
    return StackSpec(
      name=name,
      tasks=tuple(self.tasks),
      kind=self.kind,
      params=self.params,
      owner=self.owner,
      labels=self.labels,
      description=self.description,
    )


class StackKind(TypedDict):
  """A registered stack kind, from `GET /api/stack-kinds`."""

  kind: str
  doc: str | None
  """The class's own docstring."""
  schema: dict[str, Any]
  """The params model's JSON schema, closed: unknown keys are refused."""


class PlanResponse(TypedDict):
  """A plan, and with `confirm`, what applying it did and the stack after."""

  plan: Plan
  result: NotRequired[ApplyResult]
  """Present once applied: `ok` false if a step failed (the stack is then `failed`)."""
  stack: NotRequired[StackState]
  """The stack after applying; absent once deleted."""


class BatchResponse(TypedDict):
  """`pause --all` or `resume --all`: one plan per stack in the order they would
  be applied, the batch's token, and with `confirm`, what each did."""

  action: Literal['pause', 'resume']
  token: str
  plans: list[Plan]
  results: NotRequired[dict[str, ApplyResult]]
  """By stack, in the order applied; a plan blocked when its turn came, or an
  error, is a failed result with its reason."""


class StacksEvent(TypedDict):
  """Every stack, sent right after the websocket's snapshot."""

  t: Literal['stacks']
  data: list[StackState]


class StackEvent(TypedDict):
  """A stack's spec, status or drift changed."""

  t: Literal['stack']
  data: StackState


class StackRemovedEvent(TypedDict):
  """A stack was deleted."""

  t: Literal['stack_removed']
  name: str
