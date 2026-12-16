"""RPC member declarations (docs: concepts/requirements.md#using-a-handle)."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  Awaitable,
  Callable,
  Concatenate,
  Generic,
  ParamSpec,
  TypeVar,
  cast,
  overload,
)
from dataclasses import dataclass, field
import copy

if TYPE_CHECKING:
  from .process import Process

P = ParamSpec('P')
T = TypeVar('T')
ProcT = TypeVar('ProcT', bound='Process[Any]')
OwnerT = TypeVar('OwnerT', bound='Process[Any]')

DEFAULT_TIMEOUT = 5.0
"""Default RPC deadline in seconds."""


@dataclass(eq=False)
class RPC(Generic[ProcT, P, T]):
  """A method explicitly exposed to dependents.

  Accessed on the class (`Hedger.exposure`), it's typed by that class, so
  `Handle[P].call` only accepts RPCs of `P`. Accessed on an instance, it's the
  plain bound method, for the owner to call itself.
  """

  method: Callable[Concatenate[ProcT, P], Awaitable[T]]
  timeout: float = DEFAULT_TIMEOUT
  """Deadline in seconds for a call through a handle."""
  owner: 'type[Process[Any]]' = field(init=False, repr=False)
  name: str = field(init=False, repr=False)

  def __set_name__(self, owner: 'type[Process[Any]]', name: str):
    self.owner = owner
    self.name = name

  @overload
  def __get__(self, instance: None, owner: type[OwnerT]) -> 'RPC[OwnerT, P, T]': ...
  @overload
  def __get__(self, instance: ProcT, owner: type[Any]) -> Callable[P, Awaitable[T]]: ...
  def __get__(self, instance: ProcT | None, owner: type[Any]) -> Any:
    if instance is None:
      return cast('RPC[Any, P, T]', self)

    async def bound(*args: P.args, **kwargs: P.kwargs) -> T:
      return await self.method(instance, *args, **kwargs)

    return bound

  def with_timeout(self, timeout: float, /) -> 'RPC[ProcT, P, T]':
    """Copy of this RPC with another deadline, for a single call.

    Examples:
      ```python
      await self.collateral.call(CollateralManager.reserve.with_timeout(10), amount)
      ```
    """
    if not timeout > 0:
      raise ValueError('timeout must be positive')
    other = copy.copy(self)
    other.timeout = timeout
    return other

  async def invoke(self, instance: ProcT, /, *args: P.args, **kwargs: P.kwargs) -> T:
    """Run the method on `instance`, without any deadline."""
    return await self.method(instance, *args, **kwargs)
