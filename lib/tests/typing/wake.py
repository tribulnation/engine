# pyright: strict
"""Type-level checks for `wake_on`; run `pyright tests/typing`, not pytest."""

from typing_extensions import AsyncIterator, assert_type

from tribulnation.engine import wake_on
from tribulnation.engine.process import BaseParams, Handle, Process, State


class Book(Process[BaseParams]):
  """One market's book."""

  book = State[int](0)


class Positions(Process[BaseParams]):
  """Account positions."""

  positions = State[int](0)


class Quoter(Process[BaseParams]):
  """Quotes over positions and several books."""

  @Handle.require(Positions)
  def positions(self) -> str:
    return 'main'

  @Handle.require_all(Book, optional=True)
  def books(self) -> set[str]:
    return {'btc', 'eth'}

  async def run(self):
    assert_type(wake_on((self.books, Book.book)), AsyncIterator[None])
    async for _ in wake_on(
      (self.positions, Positions.positions), (self.books, Book.book), every=1
    ):
      pass
    wake_on((self.books, Positions.positions))  # pyright: ignore[reportArgumentType]
    wake_on(
      (self.books, Book.book),
      (self.positions, Book.book),  # pyright: ignore[reportArgumentType]
    )
    wake_on((self.books, Book.book), every='1')  # pyright: ignore[reportArgumentType]
