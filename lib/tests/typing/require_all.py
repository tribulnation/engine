# pyright: strict
"""Type-level checks for `Handle.require_all`; run `pyright tests/typing`, not pytest."""

from typing_extensions import Mapping, assert_type

from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  RequirementAll,
  State,
)


class BookParams(BaseParams):
  market: str


class Book(Process[BookParams]):
  """One market's book."""

  live = State[bool](False)
  depth = State[int](0)


class RouterParams(BaseParams):
  hedges: list[str]


class Router(Process[RouterParams]):
  """Routes hedges over one book per market."""

  @Handle.require_all(Book, when=Book.live, optional=True)
  def books(self) -> dict[str, BookParams]:
    return {m: BookParams(market=m) for m in self.params.hedges}

  @Handle.require_all(Book)
  def plain(self):
    return set(self.params.hedges)

  @Handle.require_all(Book)
  def frozen(self) -> frozenset[str]:
    return frozenset(self.params.hedges)

  @Handle.require_all(Book)  # pyright: ignore[reportArgumentType]
  def listed(self) -> list[str]:
    return self.params.hedges

  @Handle.require_all(Book)  # pyright: ignore[reportArgumentType]
  def single(self) -> str:
    return self.params.hedges[0]

  @Handle.require_all(Book)  # pyright: ignore[reportArgumentType]
  def pairs(self) -> list[tuple[str, BookParams]]:
    return [(m, BookParams(market=m)) for m in self.params.hedges]

  async def run(self):
    assert_type(Router.books, RequirementAll[Router, Book])
    assert_type(self.books, Mapping[str, Handle[Book]])
    assert_type(self.plain, Mapping[str, Handle[Book]])
    assert_type(self.frozen, Mapping[str, Handle[Book]])
    for id, book in self.books.items():
      assert_type(id, str)
      assert_type(book.get(Book.depth), int)
    self.books['eth'] = self.books['btc']  # pyright: ignore[reportIndexIssue]
