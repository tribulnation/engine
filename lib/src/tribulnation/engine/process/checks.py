"""Checks of a process class's declarations when it's defined: durable States, requirements, loops, handlers, `run()` (docs: concepts/processes.md)."""

from typing_extensions import TYPE_CHECKING, Any, Callable, TypeVar, get_args
import inspect
import math

import pydantic

from .declare import Handler, Loop, WakeSource
from .handle import BaseRequirement, RequirementAll
from .rpc import RPC
from .state import Derived, Readable, State
from .stream import DEFAULT_OVERFLOW, DEFAULT_QUEUE_SIZE, Stream
from .uses import member_name

if TYPE_CHECKING:
  from .process import BaseParams, Process


def is_member(process: 'type[Process[Any]]', member: object, /) -> bool:
  """Whether `member` is a State, Derived value or Stream of `process`."""
  members = process.members
  return any(member is m for m in [*members.states.values(), *members.streams.values()])


def requirement_name(requirement: BaseRequirement[Any, Any], /) -> str:
  """`Maker.om`."""
  return f'{requirement.owner.__name__}.{requirement.name}'


def params_list(function: Callable[..., Any], /) -> str:
  """`self, value`: a function's parameter names."""
  return ', '.join(inspect.signature(function).parameters)


def check_durable(state: State[Any, Any], /):
  """Check that a durable State declares its type, `State[T](...)`, JSON-serializable and without type variables.

  Raises:
    TypeError: naming the State, if it doesn't.
  """
  args = get_args(getattr(state, '__orig_class__', None))
  if (
    args
    and not isinstance(args[0], TypeVar)
    and not getattr(args[0], '__parameters__', ())
  ):
    try:
      pydantic.TypeAdapter(args[0])
      return
    except pydantic.PydanticSchemaGenerationError:
      pass
  raise TypeError(
    f'durable State {state.owner.__name__}.{state.name} needs its type: '
    'State[T](default, durable=True), with T JSON-serializable and without type variables'
  )


def check_declarations(
  cls: 'type[Process[Any]]',
  /,
  *,
  model: 'type[BaseParams] | None',
  default_run: Callable[..., Any],
):
  """Check a process class's durable States, requirements, loops and handlers when it's defined (docs: concepts/processes.md).

  Args:
    cls: The class being defined.
    model: Its params model; None for a generic intermediate class. Unused since
      a loop's timer is a function of `self`, checked when it's called.
    default_run: `Process.run`, which a class with loops or handlers may not override.

  Raises:
    TypeError: on the first mistake, with a message that names the fix.
  """
  members = cls.members
  for state in members.states.values():
    if isinstance(state, State) and state.durable:
      check_durable(state)
  requirements = list(members.requirements.values())
  for requirement in requirements:
    check_requirement(requirement)
  for name, loop in members.loops.items():
    check_loop(cls, f'{loop.owner.__name__}.{name}', loop, requirements)
  for name, handler in members.handlers.items():
    check_handler(cls, f'{handler.owner.__name__}.{name}', handler, requirements)
  if (members.loops or members.handlers) and cls.run is not default_run:
    kinds = [
      f'{kind} ({", ".join(names)})'
      for kind, names in (('loops', members.loops), ('handlers', members.handlers))
      if names
    ]
    raise TypeError(
      f'{cls.__name__} overrides run() and declares {" and ".join(kinds)}; put '
      'start-up work in setup() and clean-up in shutdown(), or declare no loops '
      'and handlers and write run() yourself'
    )


def check_requirement(requirement: BaseRequirement[Any, Any], /):
  """`calls` are RPCs, `reads` members, and `when` a State, of the target.

  Raises:
    TypeError: otherwise.
  """
  where = requirement_name(requirement)
  target = requirement.target
  rpcs = target.members.rpcs.values()
  for call in requirement.calls or ():
    if not (isinstance(call, RPC) and any(call.method is r.method for r in rpcs)):
      name = member_name(call)
      raise TypeError(
        f'{where}: calls=[{name}]: {name} is not an RPC of {target.__name__}'
      )
  for read in requirement.reads or ():
    name = member_name(read)
    if not isinstance(read, (State, Derived, Stream)):
      raise TypeError(
        f'{where}: reads=[{name}]: {name} is not a State, Derived value or Stream'
      )
    if not is_member(target, read):
      raise TypeError(
        f'{where}: reads=[{name}]: {name} is not a State, Derived value or Stream of {target.__name__}'
      )
  state = requirement.when_state
  if state is not None and not any(state is s for s in target.members.states.values()):
    raise TypeError(
      f'{where}: when={member_name(state)} is not a State of {target.__name__}'
    )


def check_loop(
  cls: 'type[Process[Any]]',
  where: str,
  loop: Loop[Any],
  requirements: list[BaseRequirement[Any, Any]],
):
  """A loop's body, timer and wake sources.

  Raises:
    TypeError: on a mistake, with a message that names the fix.
  """
  if not inspect.iscoroutinefunction(loop.body):
    raise TypeError(f'{where}: a loop body must be async def')
  if len(inspect.signature(loop.body).parameters) != 1:
    raise TypeError(
      f'{where}: a loop body takes only self; it takes ({params_list(loop.body)})'
    )
  every = loop.every
  if callable(every):
    if len(inspect.signature(every).parameters) != 1:
      raise TypeError(
        f'{where}: every takes only self, like a method; it takes ({params_list(every)})'
      )
  elif every is not None and not (
    isinstance(every, (int, float))
    and not isinstance(every, bool)
    and math.isfinite(every)
    and every > 0
  ):
    raise TypeError(
      f'{where}: every={every!r} must be a finite number greater than 0, or a '
      'function of self that gives one'
    )
  for source in loop.wake_on:
    wake_source(cls, where, source, requirements)


def wake_source(
  cls: 'type[Process[Any]]',
  where: str,
  source: WakeSource,
  requirements: list[BaseRequirement[Any, Any]],
) -> tuple[BaseRequirement[Any, Any], Readable[Any, Any]]:
  """The requirement and State of one `wake_on` entry.

  Raises:
    TypeError: if it names no requirement of `cls` or several, a Stream, or a
      member not in the requirement's `reads`.
  """
  if isinstance(source, tuple):
    requirement, member = source
    name = member_name(member)
    if not any(requirement is r for r in requirements):
      other = requirement_name(requirement)
      raise TypeError(
        f'{where}: wake_on ({requirement.name}, {name}): {other} is a requirement of '
        f'{requirement.owner.__name__}, not of {cls.__name__}'
      )
    if not is_member(requirement.target, member):
      raise TypeError(
        f'{where}: wake_on {name} is not a member of {requirement.target.__name__}'
      )
  else:
    member = source
    name = member_name(member)
    found = [r for r in requirements if is_member(r.target, member)]
    if not found:
      owner = getattr(getattr(member, 'owner', None), '__name__', '?')
      raise TypeError(f'{where}: wake_on {name}: {cls.__name__} requires no {owner}')
    if len(found) > 1:
      times = 'twice' if len(found) == 2 else f'{len(found)} times'
      names = ', '.join(r.name for r in found)
      raise TypeError(
        f'{where}: wake_on {name}: {cls.__name__} requires {found[0].target.__name__} '
        f'{times} ({names}); write ({found[0].name}, {name})'
      )
    requirement = found[0]
  if isinstance(member, Stream):
    raise TypeError(
      f'{where}: wake_on {name} is a Stream; handle Streams with @Process.on'
    )
  if requirement.reads is not None and not any(member is r for r in requirement.reads):
    raise TypeError(
      f'{where}: wake_on {name} is not in reads of {requirement_name(requirement)}; '
      'add it to reads=[...]'
    )
  return requirement, member


def wake_sources(
  cls: 'type[Process[Any]]', loop: Loop[Any], /
) -> list[tuple[BaseRequirement[Any, Any], Readable[Any, Any]]]:
  """The requirement and State of each of a loop's `wake_on` entries, as checked at definition."""
  found = list(cls.members.requirements.values())
  return [wake_source(cls, loop.name, s, found) for s in loop.wake_on]


def check_handler(
  cls: 'type[Process[Any]]',
  where: str,
  handler: Handler[Any, ..., Any],
  requirements: list[BaseRequirement[Any, Any]],
):
  """A handler's method, requirement, member and options.

  Raises:
    TypeError: on a mistake, with a message that names the fix.
  """
  function = handler.function
  requirement = handler.requirement
  member = member_name(handler.member)
  if not inspect.iscoroutinefunction(function):
    raise TypeError(f'{where}: a handler must be async def')
  if not any(requirement is r for r in requirements):
    other = requirement_name(requirement)
    raise TypeError(
      f'{where}: @Process.on({other}, ...): {other} is a requirement of '
      f'{requirement.owner.__name__}, not of {cls.__name__}'
    )
  on = f'@Process.on({requirement.name}, {member})'
  if not is_member(requirement.target, handler.member):
    raise TypeError(
      f'{where}: {on}: {member} is not a member of {requirement.target.__name__}'
    )
  if requirement.reads is not None and not any(
    handler.member is r for r in requirement.reads
  ):
    raise TypeError(
      f'{where}: {on}: {member} is not in reads of {requirement_name(requirement)}; '
      'add it to reads=[...]'
    )
  every = isinstance(requirement, RequirementAll)
  wanted = 3 if every else 2
  if len(inspect.signature(function).parameters) != wanted:
    takes = '(self, id, value)' if every else '(self, value)'
    kind = f'{requirement.name} (require_all)' if every else requirement.name
    raise TypeError(
      f'{where}: a handler of {kind} takes {takes}; it takes ({params_list(function)})'
    )
  options = (
    handler.queue_size != DEFAULT_QUEUE_SIZE or handler.overflow != DEFAULT_OVERFLOW
  )
  if options and handler.kind != 'stream':
    raise TypeError(f'{where}: queue_size and overflow apply to Streams only')
