"""The `Process` base class (docs: concepts/processes.md#params-and-name)."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  Awaitable,
  Callable,
  ClassVar,
  Concatenate,
  Generic,
  ParamSpec,
  TypeVar,
  cast,
  get_args,
  get_origin,
  overload,
)
from collections.abc import Mapping
from dataclasses import dataclass, field
import inspect
import logging
import math

import pydantic

from tribulnation.engine.metrics.decl import Metric, bind_inherited

from . import declare
from .checks import check_declarations
from .declare import Handler, Loop
from .handle import BaseRequirement, Requirement, RequirementAll
from .lifecycle import RestartPolicy, StopReason
from .loops import run_declared
from .rpc import DEFAULT_TIMEOUT, RPC
from .state import Derived, Readable, State
from .stream import DEFAULT_OVERFLOW, DEFAULT_QUEUE_SIZE, OverflowPolicy, Stream

if TYPE_CHECKING:
  from tribulnation.sdk import TradingMarkets
  from .binding import Binding
  from .lifecycle import Tasks

P = ParamSpec('P')
T = TypeVar('T')
ProcT = TypeVar('ProcT', bound='Process[Any]')
SelfT = TypeVar('SelfT', bound='Process[Any]')
TargetT = TypeVar('TargetT', bound='Process[Any]')


class BaseParams(pydantic.BaseModel):
  """Base class of process params; a process without params uses it as is.

  Each field's docstring is its description (`use_attribute_docstrings`), shown
  in the dashboard's start form and the Graph page.
  """

  model_config = pydantic.ConfigDict(use_attribute_docstrings=True)


ParamsT = TypeVar('ParamsT', bound=BaseParams, default=BaseParams)
ModelT = TypeVar('ModelT', bound=BaseParams)
M = TypeVar('M', bound=pydantic.BaseModel)


MEMBER_KINDS = (RPC, State, Derived, Stream, BaseRequirement, Loop, Handler, Metric)
"""What `Members.collect` registers: only these (or None) replace an inherited member."""


@dataclass(frozen=True)
class Members:
  """Everything a process class declares for other tasks, by attribute name."""

  rpcs: dict[str, RPC[Any, ..., Any]] = field(default_factory=dict)
  states: dict[str, Readable[Any, Any]] = field(default_factory=dict)
  """States and Derived values, in declaration order."""
  streams: dict[str, Stream[Any, Any]] = field(default_factory=dict)
  requirements: dict[str, BaseRequirement[Any, Any]] = field(default_factory=dict)
  """`Requirement`s and `RequirementAll`s, in declaration order."""
  loops: dict[str, Loop[Any]] = field(default_factory=dict)
  """`@Process.loop`s, in declaration order (docs: concepts/processes.md#loops-and-handlers)."""
  handlers: dict[str, Handler[Any, ..., Any]] = field(default_factory=dict)
  """`@Process.on` handlers, in declaration order (docs: concepts/processes.md#loops-and-handlers)."""
  metrics: dict[str, Metric] = field(default_factory=dict)
  """Counters, Gauges and Histograms."""

  @classmethod
  def collect(cls, process: 'type[Process[Any]]', /) -> 'Members':
    """Collect members along the MRO; subclasses override by name.

    A member redeclared as another kind replaces it, and `x = None` removes it.
    Any other attribute (a plain method or value) leaves an inherited member in
    place, still running its original body: a plain method named like an
    inherited loop doesn't replace the loop (docs: concepts/processes.md#members).
    """
    members = cls()
    kinds = (
      members.rpcs,
      members.states,
      members.streams,
      members.requirements,
      members.loops,
      members.handlers,
      members.metrics,
    )
    shared: dict[str, set[str]] = {}
    """Names declared as a metric and as a State, Stream, RPC or requirement anywhere in the MRO."""
    for cls in reversed(process.__mro__):
      for name, value in vars(cls).items():
        if isinstance(value, (Metric, RPC, State, Derived, Stream, BaseRequirement)):
          shared.setdefault(name, set()).add(
            'metric' if isinstance(value, Metric) else 'member'
          )
        if value is None or isinstance(value, MEMBER_KINDS):
          for kind in kinds:
            kind.pop(name, None)
        if isinstance(value, RPC):
          members.rpcs[name] = value
        elif isinstance(value, (State, Derived)):
          members.states[name] = value
        elif isinstance(value, Stream):
          members.streams[name] = value
        elif isinstance(value, BaseRequirement):
          members.requirements[name] = value
        elif isinstance(value, Loop):
          members.loops[name] = value
        elif isinstance(value, Handler):
          members.handlers[name] = value
        elif isinstance(value, Metric):
          members.metrics[name] = value
    clash = sorted(name for name, seen in shared.items() if len(seen) > 1)
    bind_inherited(process, members.metrics, clash)
    return members


class Process(Generic[ParamsT]):
  """Base class for engine processes.

  Subclasses parameterize the base with their params model, implement
  `run()` or declare loops and handlers (`Process.loop`, `Process.on`; docs: concepts/processes.md#loops-and-handlers),
  and optionally `setup()` and `shutdown(reason)`. One instance is created per
  attempt, and reads its task's params as `self.params`. A `Params` alias of
  the model is optional, for `Maker.Params(...)`. A process without params
  uses `Process[BaseParams]`.

  Instances are constructed with no arguments: the runtime sets `sdk`, `log`,
  `params` and `binding`, then calls `__init__()`. So a subclass may be a
  `@dataclass` (whose fields all have defaults) or not, use mixins with their
  own `__init__`, and read `self.sdk`, `self.params`, `self.id` or States
  while initializing. Requirement key functions run before any attempt, on an
  uninitialized instance: they may read only `self.params` and `self.id`.

  Examples:
    ```python
    class MakerParams(BaseParams):
      maker: str


    class Maker(Process[MakerParams], name='dydx-maker'):
      Params = MakerParams
      restart = RestartPolicy(on='error', delay=5.0)
      quoting = State[bool](False)

      @Handle.require(Hedger, when=Hedger.connected)
      def hedger(self) -> str:
        return self.params.maker

      async def run(self): ...

      async def shutdown(self, reason: StopReason): ...
    ```
  """

  name: ClassVar[str]
  """Process name: the first part of every task key. Defaults to the lowercased class name."""
  restart: ClassVar[RestartPolicy] = RestartPolicy()
  shutdown_timeout: ClassVar[float] = 10.0
  """Time budget in seconds for `shutdown()`."""
  stop_timeout: ClassVar[float] = 5.0
  """Seconds a run may take to end once cancelled. The runtime cancels it again
  until it does; past this, it abandons the run and finishes the task as `error`."""
  unneeded_grace: ClassVar[float | None] = None
  """Seconds an auto-started task of this process stays up once nothing requires
  it; `None` uses the runtime's default. Dependents' restart delays still set
  a minimum (docs: concepts/supervision.md#auto-stop)."""
  members: ClassVar[Members] = Members()

  sdk: 'TradingMarkets'
  """Injected by the runtime before `__init__`."""
  log: logging.Logger
  """Injected by the runtime before `__init__`."""
  binding: 'Binding'
  """Injected by the runtime before `__init__`; member descriptors resolve through it."""
  params: ParamsT
  """The task's validated params. Injected by the runtime before `__init__`."""

  def __init_subclass__(cls, name: str | None = None, **kwargs: Any):
    super().__init_subclass__(**kwargs)
    if name is not None:
      cls.name = name
    elif 'name' not in cls.__dict__:
      cls.name = cls.__name__.lower()
    if not (math.isfinite(cls.shutdown_timeout) and cls.shutdown_timeout > 0):
      raise ValueError(f'{cls.__name__}.shutdown_timeout must be finite and positive')
    if not (math.isfinite(cls.stop_timeout) and cls.stop_timeout > 0):
      raise ValueError(f'{cls.__name__}.stop_timeout must be finite and positive')
    grace = cls.unneeded_grace
    if grace is not None and not (math.isfinite(grace) and grace >= 0):
      raise ValueError(f'{cls.__name__}.unneeded_grace must be finite and non-negative')
    model = None
    if not cls.__dict__.get('__parameters__'):
      model = params_model(cls)
      if 'Params' in cls.__dict__ and cls.__dict__['Params'] is not model:
        raise TypeError(f'{cls.__name__}.Params must be {model.__name__}')
    cls.members = Members.collect(cls)
    check_declarations(cls, model=model, default_run=Process.run)

  @property
  def id(self) -> str:
    """This task's id, e.g. the account a keyed service serves."""
    return self.binding.id

  @property
  def tasks(self) -> 'Tasks':
    """The control plane, attributed to this task."""
    return self.binding.tasks

  @property
  def task_key(self) -> str:
    """`name/id`, e.g. `maker/btc`: the owner name a task gives other processes."""
    return f'{self.name}/{self.id}'

  def task_id(self) -> str | None:
    """The id every task of this process must have, from its params; None (the default) allows any id.

    Like a key function, it runs on an uninitialized instance and may read
    only `self.params`. A start under another id is refused with
    `TaskIdMismatch` (docs: concepts/processes.md#details).
    """
    return None

  async def setup(self):
    """Prepare an attempt before any loop or handler starts; a no-op unless overridden (docs: concepts/processes.md#loops-and-handlers).

    Part of the attempt: an exception or a cancellation ends it, and then
    `shutdown(reason)` does not run for that attempt. So `setup()` must not
    place orders or create anything that needs undoing: it reads and prepares
    (it may cancel what an earlier attempt left), and cleanup belongs in
    `shutdown()`.
    """

  async def run(self) -> Any:
    """Run one attempt. Must reconcile with the venue rather than assume a clean state.

    By default it runs the declared loops and handlers (docs: concepts/processes.md#loops-and-handlers); a
    process that declares none must override it.
    """
    members = type(self).members
    if not (members.loops or members.handlers):
      raise NotImplementedError(
        f'{type(self).__name__} declares no loops or handlers, so it must define run()'
      )
    await run_declared(self)

  async def shutdown(self, reason: StopReason):
    """Clean up one attempt. A no-op unless overridden.

    Runs once per attempt, shielded from cancellation and bounded by
    `shutdown_timeout`, before any restart. With loops or handlers, it runs
    only if `setup()` returned, so it may assume everything `setup()` set
    exists (docs: concepts/supervision.md#cleanup).
    """

  @overload
  @staticmethod
  def rpc(
    method: Callable[Concatenate[ProcT, P], Awaitable[T]], /
  ) -> RPC[ProcT, P, T]: ...
  @overload
  @staticmethod
  def rpc(
    *, timeout: float = DEFAULT_TIMEOUT
  ) -> Callable[[Callable[Concatenate[ProcT, P], Awaitable[T]]], RPC[ProcT, P, T]]: ...
  @staticmethod
  def rpc(
    method: Callable[..., Awaitable[Any]] | None = None,
    /,
    *,
    timeout: float = DEFAULT_TIMEOUT,
  ) -> (
    RPC[Any, ..., Any] | Callable[[Callable[..., Awaitable[Any]]], RPC[Any, ..., Any]]
  ):
    """Expose a method to dependents as an RPC: `@Process.rpc`, or `@Process.rpc(timeout=10)`.

    Args:
      method: The method, when used as a bare decorator.
      timeout: Deadline in seconds of a call through a handle; a caller can
        change it per call with `with_timeout`.
    """

    def decorator(method: Callable[..., Awaitable[Any]]) -> RPC[Any, ..., Any]:
      return RPC(method, timeout)

    return decorator if method is None else decorator(method)

  loop = staticmethod(declare.loop)

  @overload
  @staticmethod
  def on(
    requirement: Requirement[SelfT, TargetT],
    member: Stream[T, TargetT] | Readable[T, TargetT],
    /,
    *,
    queue_size: int = DEFAULT_QUEUE_SIZE,
    overflow: OverflowPolicy = DEFAULT_OVERFLOW,
  ) -> Callable[
    [Callable[[SelfT, T], Awaitable[object]]], Handler[SelfT, [T], object]
  ]: ...
  @overload
  @staticmethod
  def on(
    requirement: RequirementAll[SelfT, TargetT],
    member: Stream[T, TargetT] | Readable[T, TargetT],
    /,
    *,
    queue_size: int = DEFAULT_QUEUE_SIZE,
    overflow: OverflowPolicy = DEFAULT_OVERFLOW,
  ) -> Callable[
    [Callable[[SelfT, str, T], Awaitable[object]]], Handler[SelfT, [str, T], object]
  ]: ...
  @staticmethod
  def on(
    requirement: BaseRequirement[Any, Any],
    member: Stream[Any, Any] | Readable[Any, Any],
    /,
    *,
    queue_size: int = DEFAULT_QUEUE_SIZE,
    overflow: OverflowPolicy = DEFAULT_OVERFLOW,
  ) -> Callable[[Callable[..., Awaitable[Any]]], Handler[Any, ..., Any]]:
    """Declare a handler of a required process's Stream or State (docs: concepts/processes.md#loops-and-handlers).

    On a Stream it gets every event in order; on a State, the current value
    and then the latest after updates. A `require_all` handler takes
    `(self, id, value)`, one task per entry.

    Args:
      requirement: The requirement, by its name in the class body.
      member: The Stream, State or Derived value of its process; it must be
        in the requirement's `reads`.
      queue_size: Streams only: the subscription's inbox, in events. On a
        State it must stay at its default.
      overflow: Streams only: `'fail'` (the default) ends the attempt with
        `Overflow` when the inbox is full; `'latest'` keeps the newest. On a
        State it must stay at its default.
    """
    return declare.on(requirement, member, queue_size=queue_size, overflow=overflow)

  @overload
  @staticmethod
  def derived(compute: Callable[[ProcT], T], /) -> Derived[T, ProcT]: ...
  @overload
  @staticmethod
  def derived(
    *, ui: bool = True
  ) -> Callable[[Callable[[ProcT], T]], Derived[T, ProcT]]: ...
  @staticmethod
  def derived(
    compute: Callable[[Any], Any] | None = None, /, *, ui: bool = True
  ) -> Derived[Any, Any] | Callable[[Callable[[Any], Any]], Derived[Any, Any]]:
    """Declare a value computed from this process's States and Derived values.

    The function must be synchronous and side-effect free. Its `self` is a
    read-only view that exposes only States and Derived values; whatever it
    reads becomes a dependency, so it's recomputed whenever one of those is
    set (and once at the start of every attempt). Reads of anything else, such
    as the clock, aren't tracked. An exception propagates from the `set()`
    that triggered the recomputation.

    Args:
      compute: The function, when used as a bare decorator.
      ui: Show the value live in the dashboard.

    Raises:
      TypeError: if the function is a coroutine function.

    Examples:
      ```python
      @Process.derived
      def free(self) -> Decimal:
        return self.available() - self.reserved()


      @Process.derived(ui=False)
      def book_depth(self) -> int:
        return len(self.book())
      ```
    """

    def decorator(compute: Callable[[Any], Any]) -> Derived[Any, Any]:
      if inspect.iscoroutinefunction(compute):
        raise TypeError(f'Derived function {compute.__qualname__} must be synchronous')
      return Derived(compute, ui=ui)

    return decorator if compute is None else decorator(compute)


def validate_params(
  process: type[Process[ModelT]], params: Mapping[str, Any], /
) -> ModelT:
  """Validate raw params against the process's model, refusing unknown keys (nested ones too).

  Raises:
    pydantic.ValidationError: if a field doesn't validate or a key is unknown.
  """
  return validate_model(params_model(process), params)


def validate_model(model: type[M], params: Mapping[str, Any], /) -> M:
  """Validate raw params against `model`, refusing unknown keys (nested ones too).

  A key the running code doesn't know (a typo, or a param added by a deploy the
  engine hasn't restarted on) would otherwise be dropped silently.

  Raises:
    pydantic.ValidationError: if a field doesn't validate or a key is unknown.
  """
  return model.model_validate(dict(params), extra='forbid')


def params_model(process: type[Process[ModelT]], /) -> type[ModelT]:
  """The params model of a process: `MakerParams` for `Process[MakerParams]`.

  Read from the nearest class along the MRO that parameterizes its base, so
  subclasses inherit their parent's model.

  Raises:
    TypeError: if no class in the hierarchy parameterizes its base.
  """
  if (model := generic_model(process, Process, BaseParams)) is not None:
    return cast(type[ModelT], model)
  raise TypeError(
    f'{process.__name__} must parameterize its base with a params model, '
    f'e.g. Process[{process.__name__}Params]'
  )


def generic_model(cls: type, origin: type, bound: type[M], /) -> type[M] | None:
  """The `bound` subclass given to the nearest `origin[...]` base along `cls`'s
  MRO, if any: `MakerParams` for `Process[MakerParams]`.

  A type variable (a generic intermediate class) is skipped, as is a base
  without type arguments.
  """
  for klass in cls.__mro__:
    for base in klass.__dict__.get('__orig_bases__', ()):
      base_origin = get_origin(base)
      if not (isinstance(base_origin, type) and issubclass(base_origin, origin)):
        continue
      for arg in get_args(base):
        if isinstance(arg, type) and issubclass(arg, bound):
          return arg
  return None
