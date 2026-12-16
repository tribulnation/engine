"""The runtime side of the `Binding` seam, for one attempt."""

from typing_extensions import Any, Mapping, TypeVar, cast
from dataclasses import dataclass

from tribulnation.engine.process import (
  Derived,
  Handle,
  Process,
  Requirement,
  RequirementAll,
  State,
  Stream,
  Tasks,
)

from .cells import Cell, LocalCell
from .streams import LocalPublisher
from .task import Attempt

T = TypeVar('T')
TargetT = TypeVar('TargetT', bound=Process[Any])


@dataclass(eq=False)
class LocalBinding:
  """Resolves a process instance's members to its attempt."""

  attempt: Attempt
  tasks: Tasks
  """The control plane, attributed to this task."""

  @property
  def id(self) -> str:
    """This task's id."""
    return self.attempt.task.id

  def handle(self, requirement: Requirement[Any, TargetT], /) -> Handle[TargetT]:
    """The bound handle of a requirement.

    Raises:
      RuntimeError: before the attempt's requirements hold, i.e. outside `run()`
        and `shutdown()`.
    """
    if (edge := self.attempt.edges.get(requirement.name)) is None:
      raise RuntimeError(
        f'{self.attempt.label}: {requirement.name!r} is only bound once requirements hold'
      )
    return cast(Handle[TargetT], edge.handle)

  def handles(
    self, requirement: RequirementAll[Any, TargetT], /
  ) -> Mapping[str, Handle[TargetT]]:
    """The bound handles of a `require_all` declaration, by target id.

    Raises:
      RuntimeError: before the attempt's requirements hold, i.e. outside `run()`
        and `shutdown()`.
    """
    if (handles := self.attempt.groups.get(requirement.name)) is None:
      raise RuntimeError(
        f'{self.attempt.label}: {requirement.name!r} is only bound once requirements hold'
      )
    return cast(Mapping[str, Handle[TargetT]], handles)

  def state(self, state: State[T, Any], /) -> LocalCell[T]:
    """The owner's cell for one of its States."""
    return cast(LocalCell[T], self.attempt.cells[state.name])

  def derived(self, derived: Derived[T, Any], /) -> Cell[T]:
    """The owner's cell for one of its Derived values."""
    return self.attempt.cells[derived.name]

  def stream(self, stream: Stream[T, Any], /) -> LocalPublisher[T]:
    """The owner's publisher for one of its Streams."""
    return self.attempt.publishers[stream.name]
