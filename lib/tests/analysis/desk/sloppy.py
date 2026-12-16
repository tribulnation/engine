"""The Sloppy process: every source finding of `tn engine check`."""

from tribulnation.engine import BaseParams, Handle, Process, StopReason

from .book import OrderBook
from .feed import Feed


class Sloppy(Process[BaseParams], name='sloppy'):
  """Uses what it doesn't declare."""

  @Handle.require(Feed, calls=[], reads=[Feed.mid, Feed.live])
  def feed(self) -> str:
    """Feed `x`."""
    return 'x'

  @Handle.require(OrderBook)
  def book(self) -> str:
    """Unchecked."""
    return 'b'

  @Process.loop(every=1)
  async def look(self):
    """Read the mid, and the trades it doesn't declare."""
    self.feed.get(Feed.mid)
    await peek(self.feed)
    self.book.get(OrderBook.resting)

  async def shutdown(self, reason: StopReason):
    """Call what isn't declared."""
    await self.feed.call(Feed.snapshot.with_timeout(1), 3)
    self.binding.handle(Sloppy.feed)
    self.feed._handle  # pyright: ignore[reportAttributeAccessIssue]
    self.feed.handle.get(Feed.mid)  # pyright: ignore[reportAttributeAccessIssue]
    self.feeds['y']._handle  # pyright: ignore[reportAttributeAccessIssue]
    self.feeds.copy()  # pyright: ignore[reportAttributeAccessIssue]
    self.feeds['z'].get(Feed.mid)

  @Handle.require_all(Feed, calls=[], reads=[Feed.mid])
  def feeds(self) -> set[str]:
    """Feeds `y` and `z`."""
    return {'y', 'z'}


async def peek(feed: Handle[Feed]):
  """A helper that receives the handle."""
  async with feed.subscribe(Feed.trades):
    pass
