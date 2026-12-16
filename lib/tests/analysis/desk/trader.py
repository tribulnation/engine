"""The Trader process."""

from typing_extensions import Annotated

import pydantic

from tribulnation.engine import (
  BaseParams,
  Handle,
  MarketSpec,
  Process,
  StopReason,
  TaskOf,
)

from .book import OrderBook
from .feed import Feed, FeedParams


class TraderParams(BaseParams):
  """Params of `Trader`."""

  market: MarketSpec
  """Market traded."""
  book: Annotated[str, TaskOf(OrderBook)]
  """The order book it places on."""
  hedges: list[str] = []
  """Markets watched for hedging."""
  backup: Annotated[str | None, TaskOf(OrderBook)] = None
  """An order book to fall back to, not required."""
  tick: float = pydantic.Field(default=0.5, gt=0)
  """Seconds between trades."""


class Trader(Process[TraderParams], name='trader'):
  """Places orders on a book, watching hedge feeds."""

  @Handle.require(OrderBook, calls=[OrderBook.place], reads=[], colocate=True)
  def book(self) -> str:
    """The book placed on."""
    return self.params.book

  @Handle.require_all(
    Feed, calls=[], reads=[Feed.mid], optional=True, when=lambda h: h.available
  )
  def hedges(self) -> dict[str, FeedParams]:
    """Hedge feeds, by market."""
    return {m: FeedParams(market=m, depth=1) for m in self.params.hedges}

  async def setup(self):
    """Load the market's rules."""

  def trade_every(self) -> float:
    """Seconds between trades."""
    return self.params.tick

  @Process.loop(every=trade_every, wake_on=[Feed.mid])
  async def trade(self):
    """Place one order."""
    await self.book.call(OrderBook.place, 1)
    for hedge in self.hedges.values():
      hedge.get(Feed.mid)

  async def shutdown(self, reason: StopReason):
    """Cancel the orders."""
