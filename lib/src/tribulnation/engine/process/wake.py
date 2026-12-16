"""Wake a process loop on updates of its dependencies' States, or on a timer (docs: concepts/requirements.md#using-a-handle)."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  AsyncContextManager,
  AsyncIterator,
  Callable,
  Mapping,
  TypeAlias,
  TypeVar,
  overload,
)
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from functools import partial
import asyncio

from .handle import Handle
from .state import Readable

if TYPE_CHECKING:
  from .process import Process

A = TypeVar('A', bound='Process[Any]')
B = TypeVar('B', bound='Process[Any]')
C = TypeVar('C', bound='Process[Any]')
D = TypeVar('D', bound='Process[Any]')

Source: TypeAlias = tuple[Handle[A] | Mapping[str, Handle[A]], Readable[Any, A]]
"""What `wake_on` watches: a handle, or a `require_all` mapping of handles, and a State or Derived value of their target."""

AVAILABILITY_POLL = 0.5
"""Seconds between checks for an available optional target being lost."""


@dataclass(eq=False)
class Watch:
  """One State watched through one handle, with a follower task that sets `wake` on each update.

  An optional handle's watch follows its target across losses
  (docs: concepts/requirements.md#optional-requirements), so its return wakes the loop with
  the new attempt's value; its loss is polled.
  """

  handle: Handle[Any]
  open: Callable[[], AsyncContextManager[AsyncIterator[Any]]]
  """Opens the handle's watch of the State."""
  name: str
  """The follower task's name, e.g. `wake_on btc.price`."""
  stack: AsyncExitStack | None = None
  """The open `handle.watch`, closed in the task that opened it."""
  follower: 'asyncio.Task[None] | None' = None
  """Sets `wake` on each update; `None` while the watch is closed."""
  seen: bool = True
  """Whether the target was available at the last wake-up."""

  @property
  def lost(self) -> bool:
    """Whether the target became unavailable since the last wake-up."""
    return self.seen and not self.handle.available

  async def start(self, wake: asyncio.Event):
    """Open the watch, consuming the current value if the target is available.

    Raises:
      Unavailable: on a hard handle whose target no longer holds.
    """
    stack = AsyncExitStack()
    try:
      values = await stack.enter_async_context(self.open())
      if self.handle.available:
        await anext(values)
    except BaseException:
      await stack.aclose()
      raise
    self.stack = stack
    self.follower = asyncio.create_task(follow(values, wake), name=self.name)
    self.follower.add_done_callback(lambda _: wake.set())

  async def renew(self, wake: asyncio.Event):
    """Before a run: close an ended watch, open a closed one, and note the target's availability.

    Raises:
      Exception: what ended the follower, or `Unavailable` from `start`.
    """
    await self.reap()
    if self.follower is None:
      await self.start(wake)
    self.seen = self.handle.available

  async def reap(self):
    """Close the watch if its follower ended, re-raising what ended it.

    Raises:
      Exception: what ended the follower.
    """
    if self.follower is not None and self.stack is not None and self.follower.done():
      follower, stack = self.follower, self.stack
      self.follower = self.stack = None
      await stack.aclose()
      if (error := follower.exception()) is not None:
        raise error

  async def stop(self):
    """Cancel the follower and close the watch."""
    if self.follower is not None:
      self.follower.cancel()
      await asyncio.wait([self.follower])
    if self.stack is not None:
      await self.stack.aclose()
    self.follower = self.stack = None


async def follow(values: AsyncIterator[Any], wake: asyncio.Event):
  """Set `wake` on each value of a watch."""
  async for _ in values:
    wake.set()


def handles_of(
  handles: Handle[Any] | Mapping[str, Handle[Any]], /
) -> list[Handle[Any]]:
  """The handles of a source: the handle itself, or every handle of a `require_all`."""
  return list(handles.values()) if isinstance(handles, Mapping) else [handles]


async def idle(watches: list[Watch], wake: asyncio.Event, deadline: float | None):
  """Wait for an update, a watch ending, an optional target being lost, or the deadline."""
  loop = asyncio.get_running_loop()
  while (
    not wake.is_set()
    and not any(w.lost for w in watches)
    and (deadline is None or loop.time() < deadline)
  ):
    polling = any(w.handle.optional and w.seen for w in watches)
    timeouts = [
      t
      for t in (
        None if deadline is None else deadline - loop.time(),
        AVAILABILITY_POLL if polling else None,
      )
      if t is not None
    ]
    with suppress(TimeoutError):
      async with asyncio.timeout(min(timeouts) if timeouts else None):
        await wake.wait()


@overload
def wake_on(
  *, every: float | None = None, wake: asyncio.Event | None = None
) -> AsyncIterator[None]: ...
@overload
def wake_on(
  s1: Source[A], /, *, every: float | None = None, wake: asyncio.Event | None = None
) -> AsyncIterator[None]: ...
@overload
def wake_on(
  s1: Source[A],
  s2: Source[B],
  /,
  *,
  every: float | None = None,
  wake: asyncio.Event | None = None,
) -> AsyncIterator[None]: ...
@overload
def wake_on(
  s1: Source[A],
  s2: Source[B],
  s3: Source[C],
  /,
  *,
  every: float | None = None,
  wake: asyncio.Event | None = None,
) -> AsyncIterator[None]: ...
@overload
def wake_on(
  s1: Source[A],
  s2: Source[B],
  s3: Source[C],
  s4: Source[D],
  /,
  *more: Source[Any],
  every: float | None = None,
  wake: asyncio.Event | None = None,
) -> AsyncIterator[None]: ...
async def wake_on(
  *sources: Source[Any], every: float | None = None, wake: asyncio.Event | None = None
) -> AsyncIterator[None]:
  """Wake a loop whenever a watched State of a dependency updates, or every `every` seconds.

  It yields once immediately, then after any update of a watched State or
  Derived value through any handle (as `Handle.watch` counts updates), or
  after `every` seconds since the previous wake-up without one; with `every`
  `None` there is no timer. Updates that arrive while the loop body runs
  collapse into a single next wake-up: it's level-triggered, so the body
  recomputes from current values (`handle.get`) rather than from what woke it.

  An optional handle's watch follows its target (`Handle.watch`); both its
  loss and its return wake the loop.
  A hard handle's `Unavailable` (during cleanup) propagates, as from `watch`.
  The first four sources are type-checked against their target; further
  sources are not. Closing the iterator, by leaving the loop or cancelling
  its task, closes every watch.

  Args:
    sources: Pairs of a handle, or a `require_all` mapping of handles, and a
      State or Derived value declared on their target.
    every: Seconds after the previous wake-up to wake without updates.
    wake: An event that wakes the loop like an update when set, e.g. by
      another task asking for a run now; None: only updates and the timer.

  Raises:
    Unavailable: when a watched hard handle's target no longer holds.

  Examples:
    ```python
    async for _ in wake_on(
      (self.positions, Positions.positions), (self.books, Book.book), every=1
    ):
      self.requote()
    ```
  """
  watches = [
    Watch(h, partial(h.watch, state), f'wake_on {h.id}.{state.name}')
    for handles, state in sources
    for h in handles_of(handles)
  ]
  wake = asyncio.Event() if wake is None else wake
  loop = asyncio.get_running_loop()
  try:
    while True:
      for watch in watches:
        await watch.renew(wake)
      wake.clear()
      deadline = None if every is None else loop.time() + every
      yield
      await idle(watches, wake, deadline)
  finally:
    for watch in watches:
      await watch.stop()
