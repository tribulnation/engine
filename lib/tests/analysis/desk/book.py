"""The OrderBook process."""

from typing_extensions import Annotated

from tribulnation.engine import BaseParams, Handle, Process, State, TaskOf

from .feed import Feed, FeedParams


class BookParams(BaseParams):
  """Params of `OrderBook`."""

  feed: Annotated[str, TaskOf(Feed)]
  """The feed it rests orders on."""
  size: int = 1
  """Order size."""


class OrderBook(Process[BookParams], name='order-book'):
  """Rests orders around a feed's mid."""

  @Handle.require(
    Feed,
    calls=[],
    reads=[Feed.mid, Feed.trades],
    when=Feed.live,
    colocate=True,
  )
  def feed(self) -> tuple[str, FeedParams]:
    """The feed priced from."""
    return self.params.feed, FeedParams(market=self.params.feed)

  resting = State[list[int]]([])
  """Resting order sizes."""

  @Process.rpc
  async def place(self, size: int) -> None:
    """Rest an order."""
    self.resting.set([*self.resting(), size])

  @Process.loop(wake_on=[Feed.mid])
  async def requote(self):
    """Move the orders to the mid."""
    self.feed.get(Feed.mid)

  @Process.on(feed, Feed.trades, queue_size=50, overflow='latest')
  async def on_trade(self, size: int):
    """Count a trade."""
