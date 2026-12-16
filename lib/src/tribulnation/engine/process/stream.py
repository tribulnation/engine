"""Stream member declarations (docs: concepts/requirements.md#using-a-handle)."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  Generic,
  Protocol,
  TypeVar,
  cast,
  overload,
)
from dataclasses import dataclass, field

from tribulnation.sdk.core import OverflowPolicy

if TYPE_CHECKING:
  from .process import Process

T = TypeVar('T')
EventT = TypeVar('EventT', contravariant=True)
OwnerT = TypeVar('OwnerT', bound='Process[Any]', default=Any)
NewOwnerT = TypeVar('NewOwnerT', bound='Process[Any]')

DEFAULT_QUEUE_SIZE = 1000
"""Default bounded inbox size per subscription."""

DEFAULT_OVERFLOW: OverflowPolicy = 'fail'
"""Default overflow policy per subscription."""


class Overflow(Exception):
  """A `'fail'` subscription fell behind: its inbox was full when an event arrived.

  Raised from the subscription after its buffered events; the triggering event
  and later ones are not delivered (docs: concepts/requirements.md#using-a-handle).
  """


class Publisher(Protocol[EventT]):
  """The owner's view of one of its Streams."""

  def publish(self, event: EventT, /):
    """Deliver `event` to every current subscriber, without blocking."""
    ...


@dataclass(eq=False)
class Stream(Generic[T, OwnerT]):
  """Discrete events, e.g. `Stream[Fill]()`.

  Accessed on the class (`Maker.fills`), it's typed by that class, so
  `Handle[P].subscribe` only accepts Streams of `P`. Accessed on an instance,
  it's the owner's `Publisher`. Events are immutable; nothing is replayed.

  Args:
    ui: Forward its events to the manager's external consumers (the
      `/api/ws?streams=` feed and `/api/streams`); off by default, so high-rate
      internal streams (books, feeds) never leave their worker.
  """

  ui: bool = field(default=False, kw_only=True)
  owner: 'type[Process[Any]]' = field(init=False, repr=False)
  name: str = field(init=False, repr=False)

  def __set_name__(self, owner: 'type[Process[Any]]', name: str):
    self.owner = owner
    self.name = name

  @overload
  def __get__(
    self, instance: None, owner: type[NewOwnerT]
  ) -> 'Stream[T, NewOwnerT]': ...
  @overload
  def __get__(self, instance: 'Process[Any]', owner: type[Any]) -> Publisher[T]: ...
  def __get__(self, instance: 'Process[Any] | None', owner: type[Any]):
    if instance is None:
      return cast('Stream[T, Any]', self)
    return instance.binding.stream(self)
