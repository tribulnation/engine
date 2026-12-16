"""Checked handles: only declared calls and reads pass; a violation is logged, recorded and ends the attempt (docs: concepts/requirements.md#declared-uses)."""

from typing_extensions import Any
import asyncio
import logging

import pytest

from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  State,
  StopReason,
  Stream,
  UndeclaredUse,
)
from tribulnation.engine.process.uses import CheckedHandle, violations
from tribulnation.engine.runtime import Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio

seen: dict[str, Any] = {}
"""What the bodies saw, by name."""


@pytest.fixture(autouse=True)
def reset():
  seen.clear()


class Book(Process[BaseParams], name='uses-book'):
  """A target with RPCs, States and a Stream."""

  live = State[bool](True)
  depth = State[int](3)
  hidden = State[int](0)
  trades = Stream[int]()

  @Process.rpc
  async def size(self, n: int) -> int:
    """Twice `n`."""
    return 2 * n

  @Process.rpc
  async def secret(self) -> int:
    """Not declared by the dependents."""
    return 1

  async def run(self):
    await asyncio.Event().wait()


class Other(Process[BaseParams], name='uses-other'):
  """Has an RPC named like Book's."""

  @Process.rpc
  async def size(self, n: int) -> int:
    """Not Book's."""
    return n

  async def run(self): ...


class Reader(Process[BaseParams], name='uses-reader'):
  """Declares one call and two reads on its book, and none on its books."""

  @Handle.require(Book, calls=[Book.size], reads=[Book.depth, Book.trades])
  def book(self) -> str:
    """Book `a`."""
    return 'a'

  @Handle.require_all(Book, calls=[], reads=[Book.depth])
  def books(self) -> set[str]:
    """Books `b` and `c`."""
    return {'b', 'c'}

  @Handle.require(Book, calls=[Book.size])
  def priced(self) -> str:
    """Book `e`: calls checked, reads not."""
    return 'e'

  @Handle.require(Book)
  def loose(self) -> str:
    """Unchecked."""
    return 'd'

  async def run(self):
    seen['self'] = self
    await asyncio.Event().wait()

  async def shutdown(self, reason: StopReason):
    if seen.get('in_shutdown'):
      try:
        self.book.get(Book.hidden)
      except UndeclaredUse as e:
        seen['shutdown'] = e


async def reader(runtime: Runtime, until: Until) -> Reader:
  """A running reader."""
  await runtime.start(Reader, 'r')
  await until(lambda: 'self' in seen)
  return seen['self']


async def test_declared_uses_pass(runtime: Runtime, until: Until):
  r = await reader(runtime, until)
  assert isinstance(r.book, CheckedHandle)
  assert await r.book.call(Book.size, 3) == 6
  assert await r.book.call(Book.size.with_timeout(1), 4) == 8
  assert r.book.get(Book.depth) == 3
  async with r.book.watch(Book.depth) as values:
    assert await anext(values) == 3
  async with r.book.subscribe(Book.trades):
    pass
  assert (r.book.id, r.book.status, r.book.available, r.book.optional) == (
    'a',
    'running',
    True,
    False,
  )
  assert violations(r).first is None


async def test_an_undeclared_call_raises_when_awaited(runtime: Runtime, until: Until):
  r = await reader(runtime, until)
  call = r.book.call(Book.secret)
  with pytest.raises(UndeclaredUse) as error:
    await call
  assert str(error.value) == (
    'uses-reader/r: Reader.book calls Book.secret, which is not declared; add Book.secret '
    'to calls=[...] of Reader.book (declared calls: size)'
  )


async def test_a_same_named_rpc_of_another_class_is_refused(
  runtime: Runtime, until: Until
):
  r = await reader(runtime, until)
  with pytest.raises(UndeclaredUse, match='calls Other.size'):
    await r.book.call(Other.size, 1)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize('method', ['get', 'watch', 'subscribe'])
async def test_undeclared_reads_raise_at_once(
  runtime: Runtime, until: Until, method: str
):
  r = await reader(runtime, until)
  member = Book.live if method != 'subscribe' else Stream[int]()
  with pytest.raises(UndeclaredUse) as error:
    getattr(r.book, method)(member)
  assert 'Reader.book reads' in str(error.value)
  assert '(declared reads: depth, trades)' in str(error.value)


async def test_require_all_entries_are_checked(runtime: Runtime, until: Until):
  r = await reader(runtime, until)
  assert set(r.books) == {'b', 'c'} and r.books is r.books
  assert r.books['b'].get(Book.depth) == 3
  with pytest.raises(
    UndeclaredUse, match=r'Reader.books calls Book.size.*\(declared calls: none\)'
  ):
    await r.books['c'].call(Book.size, 1)


async def test_calls_and_reads_are_checked_each_on_its_own(
  runtime: Runtime, until: Until
):
  r = await reader(runtime, until)
  assert r.priced.get(Book.hidden) == 0
  with pytest.raises(UndeclaredUse, match='Reader.priced calls Book.secret'):
    await r.priced.call(Book.secret)


async def test_the_runtime_handle_is_not_reachable_by_a_public_name(
  runtime: Runtime, until: Until
):
  r = await reader(runtime, until)
  for name in ('handle', 'requirement', 'instance'):
    with pytest.raises(AttributeError):
      getattr(r.book, name)
  with pytest.raises(AttributeError):
    r.book.extra = 1  # pyright: ignore[reportAttributeAccessIssue]


async def test_without_calls_or_reads_the_handle_is_unchecked(
  runtime: Runtime, until: Until
):
  r = await reader(runtime, until)
  assert not isinstance(r.loose, CheckedHandle)
  assert await r.loose.call(Book.secret) == 1 and r.loose.get(Book.hidden) == 0


class Swallower(Process[BaseParams], name='uses-swallower'):
  """Catches every exception around an undeclared call, as hedge paths do."""

  @Handle.require(Book, calls=[Book.size])
  def book(self) -> str:
    """Book `a`."""
    return 'a'

  @Process.loop(every=0.05)
  async def hedge(self):
    """Call what isn't declared, and swallow the error."""
    try:
      await self.book.call(Book.secret)
    except Exception as e:
      seen['swallowed'] = e


async def test_a_swallowed_violation_still_ends_the_attempt(
  runtime: Runtime, until: Until, caplog: pytest.LogCaptureFixture
):
  caplog.set_level(logging.ERROR)
  await runtime.start(Swallower, 's')
  await until(
    lambda: (i := runtime.get(Swallower, 's')) is not None and i.error is not None
  )
  info = runtime.get(Swallower, 's')
  assert info is not None and info.error is not None
  assert info.error.startswith(
    'UndeclaredUse: uses-swallower/s: Swallower.book calls Book.secret'
  )
  assert isinstance(seen['swallowed'], UndeclaredUse)
  assert any('UndeclaredUse' in r.getMessage() for r in caplog.records)


async def test_in_shutdown_a_violation_is_logged_and_raised_at_the_call(
  runtime: Runtime, until: Until, caplog: pytest.LogCaptureFixture
):
  await reader(runtime, until)
  seen['in_shutdown'] = True
  await runtime.stop(Reader, 'r')
  assert isinstance(seen['shutdown'], UndeclaredUse)
  assert 'Reader.book reads Book.hidden' in str(seen['shutdown'])
  assert any('UndeclaredUse' in r.getMessage() for r in caplog.records)
