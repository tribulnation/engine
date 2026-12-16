"""Stack classes: a kind of stack whose tasks are computed from its params (docs: concepts/stacks.md#stack-classes).

A class stack stores its `kind` and its `params` as sent. Every apply, resume
and re-apply validates the params, builds the instance and plans what its
`check()` and `tasks()` return; pause, delete and release use the tasks it last
expanded to, so they never need the class.
"""

from collections.abc import Mapping
from dataclasses import replace
import re

import pydantic
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaValue
from pydantic_core import core_schema
from typing_extensions import (
  Any,
  ClassVar,
  Generic,
  Self,
  TypeVar,
  cast,
)

from tribulnation.engine.process.process import generic_model, validate_model

from .checks import Findings, json_safe
from .model import DesiredTask, Finding, StackSpec

KIND = re.compile(r'^[a-z0-9][a-z0-9-]{0,127}$')
"""Stack kinds: lowercase letters, digits and `-`, starting with a letter or digit."""

P = TypeVar('P', bound=pydantic.BaseModel)


class Stack(Generic[P]):
  """Base class of stack kinds: a stack whose tasks are computed from its params.

  Subclasses parameterize the base with their params model and name their
  kind, the same pattern as `Process`; the engine loads them from
  `[engine] stacks`:

  ```python
  class PairParams(BaseModel):
    market: str
    quote: bool = True

  class Pair(Stack[PairParams], kind='pair'):
    def check(self) -> list[Finding]:
      if self.stack_name != self.params.market:
        return [Finding.error('name', 'name the stack after its market')]
      return []

    def tasks(self) -> list[DesiredTask]:
      ...
  ```

  `check()` and `tasks()` are pure: they read `self.params` and
  `self.stack_name`, no engine state, network or clock.
  """

  kind: ClassVar[str]
  """The kind's name, e.g. `hedge-group`: lowercase letters, digits and `-`."""
  _params_model: ClassVar[type[pydantic.BaseModel]]
  """The params model of a concrete kind (`kind_params_model`), set when it is defined."""

  def __init_subclass__(cls, kind: str | None = None, **kwargs: Any):
    super().__init_subclass__(**kwargs)
    generic = bool(cls.__dict__.get('__parameters__'))
    if kind is not None:
      if not KIND.match(kind):
        raise ValueError(
          f'{cls.__name__}: invalid kind {kind!r}: use lowercase letters, digits and "-"'
        )
      cls.kind = kind
    elif not generic:
      raise TypeError(
        f"{cls.__name__} must name its kind: class {cls.__name__}(Stack[...], kind='...')"
      )
    if not generic:
      cls._params_model = cls.kind_params_model()

  def __init__(self, stack_name: str, params: P):
    self.stack_name = stack_name
    """The stack's name."""
    self.params = params

  @classmethod
  def build(cls, stack_name: str, params: Mapping[str, Any] | P) -> Self:
    """An instance, with raw `params` validated by the params model, refusing
    unknown keys (nested ones too).

    Raises:
      pydantic.ValidationError: if a field doesn't validate or a key is unknown.
    """
    model = cast(type[P], cls._params_model)
    if isinstance(params, model):
      return cls(stack_name, params)
    return cls(stack_name, validate_model(model, cast(Mapping[str, Any], params)))

  @classmethod
  def kind_params_model(cls) -> type[P]:
    """The params model: `PairParams` for `Stack[PairParams]`, inherited by subclasses.

    Raises:
      TypeError: if no class in the hierarchy parameterizes its base.
    """
    if (model := generic_model(cls, Stack, pydantic.BaseModel)) is not None:
      return cast(type[P], model)
    raise TypeError(
      f'{cls.__name__} must parameterize its base with a params model, '
      f'e.g. Stack[{cls.__name__}Params]'
    )

  @classmethod
  def kind_schema(cls) -> dict[str, Any]:
    """The params model's JSON schema, closed as `build` validates it: every
    object from a model, dataclass or TypedDict has `additionalProperties: false`."""
    return cls._params_model.model_json_schema(schema_generator=ForbidExtra)

  def check(self) -> list[Finding]:
    """What is wrong with the params beyond their model: errors block the plan,
    warnings show in it. Ids are local; the plan shows them as `<kind>.<id>`."""
    return []

  def tasks(self) -> list[DesiredTask]:
    """The stack's tasks."""
    raise NotImplementedError(f'{type(self).__name__}.tasks() is not implemented')


class ForbidExtra(GenerateJsonSchema):
  """JSON schemas with unknown keys refused, as `extra='forbid'` validates."""

  def model_schema(self, schema: core_schema.ModelSchema) -> JsonSchemaValue:
    return closed(super().model_schema(schema))

  def dataclass_schema(self, schema: core_schema.DataclassSchema) -> JsonSchemaValue:
    return closed(super().dataclass_schema(schema))

  def typed_dict_schema(self, schema: core_schema.TypedDictSchema) -> JsonSchemaValue:
    return closed(super().typed_dict_schema(schema))


def closed(schema: JsonSchemaValue, /) -> JsonSchemaValue:
  """An object schema with `additionalProperties: false`."""
  if schema.get('type') == 'object':
    schema['additionalProperties'] = False
  return schema


Kinds = dict[str, type[Stack[Any]]]
"""Registered stack kinds by name."""


def register(kinds: Kinds, cls: type[Stack[Any]], /):
  """Add a stack class to `kinds` under its `kind`; again for the same class is a no-op.

  Raises:
    TypeError: if it names no kind (a generic base).
    ValueError: if another class has its kind.
  """
  kind = getattr(cls, 'kind', None)
  if kind is None:
    raise TypeError(f'{cls.__name__} names no stack kind')
  if (other := kinds.get(kind)) is not None and other is not cls:
    raise ValueError(
      f'stack kind {kind!r} is registered twice: by {qualified(other)} '
      f'and {qualified(cls)}'
    )
  kinds[kind] = cls


def qualified(cls: type, /) -> str:
  """`module.Class`."""
  return f'{cls.__module__}.{cls.__qualname__}'


def expand(
  spec: StackSpec, findings: Findings, *, kinds: Kinds
) -> tuple[DesiredTask, ...] | None:
  """A class stack's tasks: its params validated, its instance built, then its
  `check()` and its `tasks()` called; never raises.

  What stops it is an error in `findings` (`engine.unknown-kind`,
  `engine.invalid-stack-params`, `engine.stack-failed`), and gives `None`.
  `check()`'s findings are added as `<kind>.<id>`; with an error among them,
  `tasks()` isn't called.
  """
  kind = spec.kind
  assert kind is not None, f'{spec.name} is not a class stack'
  if (cls := kinds.get(kind)) is None:
    message = f'no stack kind named {kind!r} is registered'
    findings.error('unknown-kind', message, kind=kind)
    return None
  try:
    stack = cls.build(spec.name, spec.params or {})
  except pydantic.ValidationError as exc:
    findings.invalid('invalid-stack-params', kind, exc, kind=kind)
    return None
  except Exception as exc:
    return failed(kind, exc, findings)
  try:
    found = list(stack.check())
    if bad := [f for f in found if not isinstance(f, Finding)]:
      raise TypeError(f'check() returned {type(bad[0]).__name__}, not a Finding')
    for f in found:
      findings.add(replace(f, id=f'{kind}.{f.id}', data=json_safe(f.data)))
    if any(f.level != 'warning' for f in found):
      return None
    tasks = tuple(stack.tasks())
    if bad := [t for t in tasks if not isinstance(t, DesiredTask)]:
      raise TypeError(f'tasks() returned {type(bad[0]).__name__}, not a DesiredTask')
    return tasks
  except Exception as exc:
    return failed(kind, exc, findings)


def failed(kind: str, exc: Exception, findings: Findings, /) -> None:
  """Add `engine.stack-failed` for what a stack class raised."""
  message = f'{kind}: {type(exc).__name__}: {exc}'
  findings.error('stack-failed', message, kind=kind)
