"""State and Derived member declarations (docs: concepts/processes.md#members)."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  Callable,
  Generic,
  Protocol,
  TypeAlias,
  TypeVar,
  cast,
  get_args,
  overload,
)
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache

import pydantic

if TYPE_CHECKING:
  from .process import Process

T = TypeVar('T')
T_co = TypeVar('T_co', covariant=True)
OwnerT = TypeVar('OwnerT', bound='Process[Any]', default=Any)
NewOwnerT = TypeVar('NewOwnerT', bound='Process[Any]')


class Stale(Exception):
  """A freshness-limited State read found a value older than `max_age`."""


class ReadCell(Protocol[T_co]):
  """The owner's view of one of its Derived values: read with `()`."""

  def __call__(self) -> T_co:
    """Current value."""
    ...

  @property
  def updated_at(self) -> datetime:
    """When the current value was set or computed (or reset to the default)."""
    ...


class StateCell(ReadCell[T], Protocol[T]):
  """The owner's view of one of its States: read with `()`, write with `.set()` or `.update()`."""

  def set(self, value: T, /):
    """Publish a new value, updating `updated_at` and notifying watchers.

    Derived values of this State are recomputed before `set` returns. Setting
    a bool, number, string, bytes, Decimal or None equal to the current value
    (same type and representation) is a no-op: `updated_at` keeps the time of
    the last change, and nothing is recomputed or notified (docs: concepts/processes.md#members).

    Raises:
      Exception: whatever a Derived value's function raised; every value is
        then left as it was.
    """
    ...

  def update(self, value: T, /) -> bool:
    """`set(value)` only when it differs (`!=`) from the current value.

    Unlike `set`, which compares only scalars, this compares any value with
    `==`, e.g. a tuple of orders or a frozen dataclass rebuilt each tick, so
    readers are not notified of an equal rebuild.

    Returns:
      Whether the value was set.

    Raises:
      Exception: whatever `!=` or `set` raised.
    """
    ...


@dataclass(eq=False)
class State(Generic[T, OwnerT]):
  """A value that always has a current value, e.g. `State[bool](False)`.

  Accessed on the class (`Hedger.connected`), it's typed by that class, so
  `Handle[P].get` only accepts States of `P`. Accessed on an instance, it's the
  owner's `StateCell`. The value resets to `default` at the start of every
  attempt, unless the State is durable.

  Args:
    default: The value at the start of every attempt, or of the task's first
      one if durable.
    ui: Show the value live in the dashboard; `False` hides it, e.g. for large or
      noisy values.
    durable: Keep the value across attempts and engine restarts, until the task
      is deleted (docs: concepts/processes.md#durable-states). Needs the type,
      `State[T](...)`, which must be JSON-serializable.
  """

  default: T
  ui: bool = field(default=True, kw_only=True)
  durable: bool = field(default=False, kw_only=True)
  owner: 'type[Process[Any]]' = field(init=False, repr=False)
  name: str = field(init=False, repr=False)

  def __set_name__(self, owner: 'type[Process[Any]]', name: str):
    self.owner = owner
    self.name = name

  @cache
  def json_adapter(self) -> pydantic.TypeAdapter[T]:
    """JSON codec and validator of the declared type `T`, `State[T](...)`, for durable States.

    Raises:
      TypeError: naming the State, if `T` is missing, has type variables or isn't
        JSON-serializable.
    """
    args = get_args(getattr(self, '__orig_class__', None))
    if (
      args
      and not isinstance(args[0], TypeVar)
      and not getattr(args[0], '__parameters__', ())
    ):
      try:
        return pydantic.TypeAdapter[T](args[0])
      except pydantic.PydanticSchemaGenerationError:
        pass
    raise TypeError(
      f'durable State {self.owner.__name__}.{self.name} needs its type: '
      'State[T](default, durable=True), with T JSON-serializable and without type variables'
    )

  @overload
  def __get__(
    self, instance: None, owner: type[NewOwnerT]
  ) -> 'State[T, NewOwnerT]': ...
  @overload
  def __get__(self, instance: 'Process[Any]', owner: type[Any]) -> StateCell[T]: ...
  def __get__(self, instance: 'Process[Any] | None', owner: type[Any]):
    if instance is None:
      return cast('State[T, Any]', self)
    return instance.binding.state(self)


@dataclass(eq=False)
class Derived(Generic[T, OwnerT]):
  """A value computed from States or Derived values of its owner.

  Declare with `@Process.derived`. Readers use it like a read-only State: the
  owner with `self.free()`, others with `handle.get(P.free, max_age=...)`. It
  depends on whatever States and Derived values its function read when last
  computed, and is recomputed synchronously whenever one of them is set, so
  the dashboard and `when` follow it. It's as old as its oldest dependency.

  Args:
    compute: A synchronous, side-effect-free function of a read-only view of
      the owner, which exposes only its States and Derived values.
    ui: Show the value live in the dashboard.
  """

  compute: Callable[[Any], T]
  ui: bool = field(default=True, kw_only=True)
  owner: 'type[Process[Any]]' = field(init=False, repr=False)
  name: str = field(init=False, repr=False)

  def __set_name__(self, owner: 'type[Process[Any]]', name: str):
    self.owner = owner
    self.name = name

  @overload
  def __get__(
    self, instance: None, owner: type[NewOwnerT]
  ) -> 'Derived[T, NewOwnerT]': ...
  @overload
  def __get__(self, instance: 'Process[Any]', owner: type[Any]) -> ReadCell[T]: ...
  def __get__(self, instance: 'Process[Any] | None', owner: type[Any]):
    if instance is None:
      return cast('Derived[T, Any]', self)
    return instance.binding.derived(self)


Readable: TypeAlias = State[T, OwnerT] | Derived[T, OwnerT]
"""What handles read: a State or Derived value of `OwnerT`."""
