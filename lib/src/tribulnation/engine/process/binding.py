"""The seam between process declarations and the runtime that runs them."""

from typing_extensions import TYPE_CHECKING, Any, Mapping, Protocol, TypeVar

if TYPE_CHECKING:
  from .handle import Handle, Requirement, RequirementAll
  from .process import Process
  from .lifecycle import Tasks
  from .state import Derived, ReadCell, State, StateCell
  from .stream import Publisher, Stream

T = TypeVar('T')
TargetT = TypeVar('TargetT', bound='Process[Any]')


class Binding(Protocol):
  """What a live process instance gets from the runtime, for one attempt.

  Member descriptors resolve through it; nothing else in a process reaches
  into the runtime.
  """

  @property
  def id(self) -> str:
    """This task's id: the second part of its key."""
    ...

  @property
  def tasks(self) -> 'Tasks':
    """The control plane, attributed to this task."""
    ...

  def handle(self, requirement: 'Requirement[Any, TargetT]', /) -> 'Handle[TargetT]':
    """The resolved handle of a requirement."""
    ...

  def handles(
    self, requirement: 'RequirementAll[Any, TargetT]', /
  ) -> 'Mapping[str, Handle[TargetT]]':
    """The resolved handles of a `require_all` declaration, by target id."""
    ...

  def state(self, state: 'State[T, Any]', /) -> 'StateCell[T]':
    """The owner's cell for one of its States."""
    ...

  def derived(self, derived: 'Derived[T, Any]', /) -> 'ReadCell[T]':
    """The owner's cell for one of its Derived values."""
    ...

  def stream(self, stream: 'Stream[T, Any]', /) -> 'Publisher[T]':
    """The owner's publisher for one of its Streams."""
    ...
