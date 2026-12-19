"""The default `run()`: setup, handler subscriptions, then every loop and handler in one TaskGroup (docs: concepts/processes.md#loops-and-handlers)."""

from typing_extensions import TYPE_CHECKING, Any, AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from functools import partial
import asyncio
import math

from tribulnation.engine.metrics.builtin import TASK_HANDLER_TIME, TASK_LOOP_TIME
from tribulnation.engine.metrics.emit import BoundHistogram
from tribulnation.engine.metrics.registry import registry

from .checks import wake_sources
from .declare import Handler, Loop
from .handle import BaseRequirement, Handle, Requirement, RequirementAll, Unavailable
from .state import Readable
from .stream import OverflowPolicy, Stream
from .uses import Violations, violations
from .wake import Watch, idle

if TYPE_CHECKING:
  from .process import Process

SET_UP = '_set_up'
"""Instance attribute set once `setup()` returned."""

RESUBSCRIBE_DELAY = 0.5
"""Seconds before a Stream handler subscribes again after its stream ended or its optional target left."""


class StreamEntry:
  """One handler entry on a Stream: every event, in order, one at a time."""

  def __init__(
    self,
    handle: Handle[Any],
    stream: Stream[Any, Any],
    call: Callable[[Any], Awaitable[object]],
    *,
    queue_size: int,
    overflow: OverflowPolicy,
  ):
    # Plain attributes: a dataclass field typed by a descriptor (`stream`) would read as its `__get__` type.
    self.handle = handle
    self.stream: Stream[Any, Any] = stream
    self.call = call
    self.queue_size = queue_size
    self.overflow: OverflowPolicy = overflow
    self.events: AsyncIterator[Any] | None = None
    """The open subscription's iterator; None while closed."""
    self.stack: AsyncExitStack | None = None

  async def open(self):
    """Subscribe if the target is usable; an unavailable optional target is skipped.

    Raises:
      Unavailable: on a hard handle whose target no longer holds.
    """
    if not self.handle.optional or self.handle.available:
      stack = AsyncExitStack()
      try:
        subscription = self.handle.subscribe(
          self.stream, queue_size=self.queue_size, overflow=self.overflow
        )
        self.events = await stack.enter_async_context(subscription)
        self.stack = stack
      except Unavailable:
        await stack.aclose()
        if not self.handle.optional:
          raise

  async def close(self):
    """Close the subscription, if open."""
    stack, self.stack, self.events = self.stack, None, None
    if stack is not None:
      await stack.aclose()

  async def follow(self):
    """Call the handler per event; subscribe again `RESUBSCRIBE_DELAY` after the stream ends or an optional target leaves."""
    try:
      while True:
        if self.events is None:
          await self.open()
        if self.events is not None:
          try:
            async for event in self.events:
              await self.call(event)
          except Unavailable:
            if not self.handle.optional:
              raise
          await self.close()
        await asyncio.sleep(RESUBSCRIBE_DELAY)
    finally:
      await self.close()


class StateEntry:
  """One handler entry on a State: its current value, then the latest after updates."""

  def __init__(
    self,
    handle: Handle[Any],
    state: Readable[Any, Any],
    call: Callable[[Any], Awaitable[object]],
  ):
    # Plain attributes: a dataclass field typed by a descriptor (`state`) would read as its `__get__` type.
    self.handle = handle
    self.state: Readable[Any, Any] = state
    self.call = call
    self.event = asyncio.Event()
    name = f'on {handle.id}.{state.name}'
    self.watch = Watch(handle, partial(handle.watch, state), name)

  async def open(self):
    """Watch the State; an optional target's watch follows it across losses."""
    await self.watch.start(self.event)

  async def close(self):
    """Stop watching."""
    await self.watch.stop()

  async def follow(self):
    """Call the handler with the current value, then the latest after each update; again when an optional target returns."""
    try:
      while True:
        await self.watch.renew(self.event)
        self.event.clear()
        try:
          value = self.handle.get(self.state)
        except Unavailable:
          if not self.handle.optional:
            raise
        else:
          await self.call(value)
        await idle([self.watch], self.event, None)
    finally:
      await self.close()


Entry = StreamEntry | StateEntry


def raw_handles(
  process: 'Process[Any]', requirement: BaseRequirement[Any, Any], /
) -> dict[str | None, Handle[Any]]:
  """The runtime handles behind a requirement: one (keyed None), or one per entry of a `require_all`."""
  if isinstance(requirement, RequirementAll):
    return {id: h for id, h in process.binding.handles(requirement).items()}
  elif isinstance(requirement, Requirement):
    return {None: process.binding.handle(requirement)}
  else:
    raise TypeError(f'not a requirement: {requirement!r}')


def entries(process: 'Process[Any]', handler: Handler[Any, ..., Any], /) -> list[Entry]:
  """The entries of one handler: one per handle of its requirement."""
  method = handler.__get__(process, type(process))
  member = handler.member
  timer = TASK_HANDLER_TIME.of(process).bind()
  found: list[Entry] = []
  for id, handle in raw_handles(process, handler.requirement).items():
    call = method if id is None else partial(method, id)
    if registry.enabled:
      call = timed(call, timer)
    if isinstance(member, Stream):
      found.append(
        StreamEntry(
          handle,
          member,
          call,
          queue_size=handler.queue_size,
          overflow=handler.overflow,
        )
      )
    else:
      found.append(StateEntry(handle, member, call))
  return found


def timed(
  call: Callable[[Any], Awaitable[object]], timer: BoundHistogram, /
) -> Callable[[Any], Awaitable[object]]:
  """`call`, observing each call's duration in `task.handler_time`."""

  async def run(value: Any) -> object:
    mono = registry.clock.mono
    t0 = mono()
    try:
      return await call(value)
    finally:
      timer.observe(mono() - t0)

  return run


def loop_every(process: 'Process[Any]', loop: Loop[Any], /) -> float | None:
  """A loop's timer for this attempt: `every`, or what its function gives for `process`.

  Raises:
    ValueError: if the function gives anything but a finite number greater than 0.
    Exception: what the function raised.
  """
  if callable(loop.every):
    return every_seconds(process, loop, loop.every(process))
  else:
    return loop.every


def every_seconds(process: 'Process[Any]', loop: Loop[Any], value: object, /) -> float:
  """The seconds an `every` function gave, checked.

  Raises:
    ValueError: if `value` isn't a finite number greater than 0, naming the process and loop.
  """
  if (
    isinstance(value, (int, float))
    and not isinstance(value, bool)
    and math.isfinite(value)
    and value > 0
  ):
    return float(value)
  else:
    raise ValueError(
      f'{type(process).__name__}.{loop.name}: every gave {value!r}; it must be a '
      'finite number greater than 0'
    )


async def run_loop(process: 'Process[Any]', loop: Loop[Any], /, *, every: float | None):
  """Run a loop's body at start, then whenever woken, for the whole attempt.

  It watches the `wake_on` sources as `wake_on` does, but the timer counts
  from the end of a run: the next timed run starts `every` seconds after the
  previous one ended, however long it took.

  Args:
    process: The instance.
    loop: The loop.
    every: Its timer for this attempt, from `loop_every`; None: no timer.
  """
  cls = type(process)
  bound = loop.__get__(process, cls)
  watches = [
    Watch(h, partial(h.watch, state), f'wake_on {h.id}.{state.name}')
    for requirement, state in wake_sources(cls, loop)
    for h in raw_handles(process, requirement).values()
  ]
  clock = asyncio.get_running_loop()
  timer = TASK_LOOP_TIME.of(process).bind()
  mono = registry.clock.mono
  bound.running = True
  try:
    while True:
      for watch in watches:
        await watch.renew(bound.event)
      bound.event.clear()
      if registry.enabled:
        t0 = mono()
        await loop.body(process)
        timer.observe(mono() - t0)
      else:
        await loop.body(process)
      deadline = None if every is None else clock.time() + every
      await idle(watches, bound.event, deadline)
  finally:
    bound.running = False
    for watch in watches:
      await watch.stop()


async def watch_violations(record: Violations, /):
  """End the attempt with the first undeclared use, even if the body caught it."""
  await record.seen.wait()
  assert record.first is not None
  raise record.first


async def run_declared(process: 'Process[Any]', /):
  """The default `run()` of a process that declares loops or handlers.

  Awaits `setup()` and marks the instance set up (`may_shut_down`), ending the
  attempt at once if `setup()` used anything undeclared, even when it caught
  the error. Then it evaluates every loop's timer,
  opens every handler's subscription or watch, then runs every loop, every
  handler entry and the violation watcher in one TaskGroup until one fails or
  the attempt is cancelled.

  Raises:
    UndeclaredUse: the attempt's first undeclared use.
    ValueError: a loop's `every` function gave no finite number greater than 0.
    Exception: what a body raised, unwrapped from the TaskGroup's group when
      it's the only one.
  """
  members = type(process).members
  record = violations(process)
  await process.setup()
  vars(process)[SET_UP] = True
  if record.first is not None:
    raise record.first
  timers = {name: loop_every(process, loop) for name, loop in members.loops.items()}
  async with AsyncExitStack() as stack:
    opened: list[Entry] = []
    for handler in members.handlers.values():
      for entry in entries(process, handler):
        stack.push_async_callback(entry.close)
        await entry.open()
        opened.append(entry)
    try:
      async with asyncio.TaskGroup() as tasks:
        for name, loop in members.loops.items():
          tasks.create_task(
            run_loop(process, loop, every=timers[name]), name=f'loop {name}'
          )
        for entry in opened:
          tasks.create_task(entry.follow())
        tasks.create_task(watch_violations(record), name='undeclared uses')
    except BaseExceptionGroup as group:
      raise unwrapped(group, record) from None


def may_shut_down(process: 'Process[Any]', /) -> bool:
  """Whether the attempt may run `shutdown()`: `setup()` returned, or the process has its own `run()`, which gets no `setup()` call."""
  members = type(process).members
  return not (members.loops or members.handlers) or vars(process).get(SET_UP, False)


def unwrapped(
  group: BaseExceptionGroup[BaseException], record: Violations, /
) -> BaseException:
  """What ended the TaskGroup: the first undeclared use, else the only error, else the group."""
  if record.first is not None:
    return record.first
  leaves = list(leaves_of(group))
  return leaves[0] if len(leaves) == 1 else group


def leaves_of(group: BaseExceptionGroup[BaseException], /) -> list[BaseException]:
  """The exceptions of a group, nested groups flattened."""
  return [
    leaf
    for e in group.exceptions
    for leaf in (leaves_of(e) if isinstance(e, BaseExceptionGroup) else [e])
  ]
