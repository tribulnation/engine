"""Loop and handler declarations and the `TaskOf` and `Unit` params markers (docs: concepts/processes.md#loops-and-handlers)."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  Awaitable,
  Callable,
  Concatenate,
  Generic,
  Literal,
  ParamSpec,
  Self,
  Sequence,
  TypeAlias,
  TypeVar,
  overload,
)
from dataclasses import dataclass, field
import asyncio

from pydantic import GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from .handle import BaseRequirement
from .state import Readable
from .stream import DEFAULT_OVERFLOW, DEFAULT_QUEUE_SIZE, OverflowPolicy, Stream

if TYPE_CHECKING:
  from .process import Process

P = ParamSpec('P')
R = TypeVar('R')
SelfT = TypeVar('SelfT', bound='Process[Any]')

Member: TypeAlias = 'Readable[Any, Any] | Stream[Any, Any]'
"""A State, Derived value or Stream, as declared on its class."""
WakeSource: TypeAlias = (
  'Readable[Any, Any] | tuple[BaseRequirement[Any, Any], Readable[Any, Any]]'
)
"""What a loop wakes on: `P.state`, or `(requirement, P.state)` when the class requires `P` twice."""


@dataclass(frozen=True)
class TaskOf:
  """Marks a params field as the id of a task of `process`: `Annotated[str, TaskOf(Router)]` (docs: concepts/processes.md#details).

  It adds `{"format": "task-id", "process": "router"}` to the field's JSON
  schema, and `tn engine check` verifies the id names a configured or
  auto-started task (C002). It changes nothing at runtime: the value is a str.
  """

  process: 'type[Process[Any]]'

  def __get_pydantic_json_schema__(
    self, core_schema: CoreSchema, handler: GetJsonSchemaHandler
  ) -> JsonSchemaValue:
    schema = handler(core_schema)
    return {**schema, 'format': 'task-id', 'process': self.process.name}


@dataclass(frozen=True)
class Unit:
  """Names a params field's unit for the dashboard: `Annotated[Decimal, Unit('bps')]` (docs: concepts/processes.md#details).

  It adds `"unit"` to the field's JSON schema: the name, or `{"quote": "market"}` for
  `Unit(quote='market')`. It changes nothing at runtime: the value is stored and sent as is.

  Raises:
    ValueError: if both or neither of `name` and `quote` are given.
  """

  name: str | None = None
  """What the dashboard shows by the value, such as `'bps'`, `'s'` or `'USDT'`. With `'%'` the value is a fraction, shown and typed as a percentage: 0.5 as 50%."""
  quote: str | None = field(default=None, kw_only=True)
  """Name of the model's `MarketId` field whose quote currency is the unit."""

  def __post_init__(self):
    if (self.name is None) == (self.quote is None):
      raise ValueError(
        "a Unit takes a name or a quote: Unit('bps'), Unit(quote='market')"
      )

  def __get_pydantic_json_schema__(
    self, core_schema: CoreSchema, handler: GetJsonSchemaHandler
  ) -> JsonSchemaValue:
    unit = {'quote': self.quote} if self.name is None else self.name
    return {**handler(core_schema), 'unit': unit}


class BoundLoop:
  """A loop of one process instance (one attempt): `self.quote.wake()`, `await self.quote.run_once()`.

  Not callable, so a handler can't start a second, overlapping run.
  """

  def __init__(self, loop: 'Loop[Any]', instance: 'Process[Any]'):
    # Plain attributes: a dataclass field typed by a descriptor (`Loop`) would read as its `__get__` type.
    self.loop: Loop[Any] = loop
    self.instance: Process[Any] = instance
    self.event = asyncio.Event()
    """Set by `wake()`; the default `run()` passes it to `wake_on` as `wake`."""
    self.running = False
    """The default `run()` runs this loop in the current attempt."""

  def wake(self):
    """Start the next run now, or right after the current one."""
    self.event.set()

  async def run_once(self):
    """Run the body once, for tests.

    Raises:
      RuntimeError: if this loop is running in the current attempt.
    """
    if self.running:
      raise RuntimeError(
        f'{self.loop.owner.__name__}.{self.loop.name} is running in this attempt; '
        'call wake() instead'
      )
    await self.loop.body(self.instance)


@dataclass(eq=False)
class Loop(Generic[SelfT]):
  """A loop declared with `@Process.loop`: its body, timer and the States it wakes on (docs: concepts/processes.md#loops-and-handlers)."""

  body: Callable[[SelfT], Awaitable[object]]
  every: float | Callable[[SelfT], float] | None = None
  """Seconds from the end of a run to the next one without other wakes, or a function of the instance giving them, called once per attempt; None: no timer."""
  wake_on: tuple[WakeSource, ...] = ()
  owner: 'type[Process[Any]]' = field(init=False, repr=False)
  name: str = field(init=False, repr=False)

  def __set_name__(self, owner: 'type[Process[Any]]', name: str):
    self.owner = owner
    self.name = name

  @overload
  def __get__(self, instance: None, owner: type[Any]) -> Self: ...
  @overload
  def __get__(self, instance: SelfT, owner: type[Any]) -> BoundLoop: ...
  def __get__(self, instance: SelfT | None, owner: type[Any]) -> Any:
    if instance is None:
      return self
    loops: dict[str, BoundLoop] = vars(instance).setdefault('_bound_loops', {})
    return loops.setdefault(self.name, BoundLoop(self, instance))


class Handler(Generic[SelfT, P, R]):
  """A handler declared with `@Process.on`: its method and the member it follows (docs: concepts/processes.md#loops-and-handlers).

  On an instance it's the bound method, for tests: `await maker.record_fill(fill)`.
  """

  owner: 'type[Process[Any]]'
  name: str

  def __init__(
    self,
    function: Callable[Concatenate[SelfT, P], Awaitable[R]],
    requirement: BaseRequirement[Any, Any],
    member: Member,
    queue_size: int,
    overflow: OverflowPolicy,
  ):
    # Plain attributes: a dataclass field typed by a descriptor (`member`) would read as its `__get__` type.
    self.function = function
    self.requirement = requirement
    self.member: Member = member
    self.queue_size = queue_size
    """Streams only: the subscription's inbox."""
    self.overflow: OverflowPolicy = overflow
    """Streams only: what a full inbox does."""

  def __set_name__(self, owner: 'type[Process[Any]]', name: str):
    self.owner = owner
    self.name = name

  @property
  def kind(self) -> Literal['state', 'stream']:
    """Whether it follows a Stream (every event) or a State (the latest value)."""
    return 'stream' if isinstance(self.member, Stream) else 'state'

  @overload
  def __get__(self, instance: None, owner: type[Any]) -> Self: ...
  @overload
  def __get__(self, instance: SelfT, owner: type[Any]) -> Callable[P, Awaitable[R]]: ...
  def __get__(self, instance: SelfT | None, owner: type[Any]) -> Any:
    if instance is None:
      return self
    return self.function.__get__(instance, owner)


def loop(
  *,
  every: float | Callable[[SelfT], float] | None = None,
  wake_on: Sequence[WakeSource] = (),
) -> Callable[[Callable[[SelfT], Awaitable[object]]], Loop[SelfT]]:
  """`@Process.loop`: declare a loop over an `async def name(self)` body (docs: concepts/processes.md#loops-and-handlers).

  The body runs once at start, then whenever woken: by `self.name.wake()`, an
  update of a `wake_on` State, or the timer. Wakes during a run collapse into
  one next run; runs never overlap.

  Args:
    every: Seconds from the end of a run to the next one when nothing else
      wakes it, finite and greater than 0; or a function of the instance
      that gives them, called once per attempt after `setup()`, whose value
      ends the attempt with `ValueError` unless it's a finite number greater
      than 0. A method of the class (`every=quote_every`, returning
      `self.params.tick`) is type-checked like any method; a lambda's `self`
      is not typed. None (the default): no timer.
    wake_on: States or Derived values of required processes (`P.state`, or
      `(requirement, P.state)` when `P` is required twice) whose updates start
      the next run; each must be in the requirement's `reads`.
  """

  def decorator(body: Callable[[SelfT], Awaitable[object]]) -> Loop[SelfT]:
    return Loop(body, every, tuple(wake_on))

  return decorator


def on(
  requirement: BaseRequirement[Any, Any],
  member: Member,
  /,
  *,
  queue_size: int = DEFAULT_QUEUE_SIZE,
  overflow: OverflowPolicy = DEFAULT_OVERFLOW,
) -> Callable[[Callable[..., Awaitable[Any]]], Handler[Any, ..., Any]]:
  """The decorator behind `Process.on`, which types it per requirement kind."""

  def decorator(function: Callable[..., Awaitable[Any]]) -> Handler[Any, ..., Any]:
    return Handler(function, requirement, member, queue_size, overflow)

  return decorator
