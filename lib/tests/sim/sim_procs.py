"""A toy process the harness tests run on the sim: it quotes both sides and takes on request, through the SDK."""

from decimal import Decimal
import asyncio

from tribulnation.sdk.market import Market

from tribulnation.engine import BaseParams, Process, RestartPolicy, State, StopReason


class QuoterParams(BaseParams):
  """Where and how much to quote."""

  market: str
  qty: Decimal = Decimal('0.1')
  interval: float = 0.05


class Quoter(Process[QuoterParams]):
  """Joins the best bid and ask with post-only quotes, requoting every `interval`; takes with IOCs on request."""

  quotes = State[int](0)
  """Quotes placed so far."""
  filled = State[Decimal](Decimal(0))
  """Signed sum of this attempt's fills, from the trades stream."""

  def __init__(self):
    self.market: Market | None = None

  @Process.rpc
  async def take(self, qty: Decimal) -> Decimal:
    """Buy (or sell, negative) `qty` with an IOC 1% through the book; returns the filled size."""
    market = await self.sdk.market(self.params.market)
    book = await market.depth(levels=1)
    limit = (
      book.best_ask.price * Decimal('1.01')
      if qty > 0
      else book.best_bid.price * Decimal('0.99')
    )
    order = {'type': 'MARKET', 'qty': qty, 'price': limit.quantize(Decimal('0.1'))}
    response = await market.place_order(order)  # type: ignore[arg-type]
    return response.filled_qty or Decimal(0)

  async def run(self):
    self.market = market = await self.sdk.market(self.params.market)
    await market.cancel_open_orders()
    async with asyncio.TaskGroup() as group:
      group.create_task(self.fills(market))
      while True:
        book = await market.depth(levels=1)
        await market.cancel_open_orders()
        qty = self.params.qty
        results = await market.place_orders([
          {'type': 'POST_ONLY', 'qty': qty, 'price': book.best_bid.price},
          {'type': 'POST_ONLY', 'qty': -qty, 'price': book.best_ask.price},
        ])
        self.quotes.set(
          self.quotes() + sum(not isinstance(r, Exception) for r in results)
        )
        await asyncio.sleep(self.params.interval)

  async def fills(self, market: Market):
    """Sum this attempt's fills."""
    async with market.trades_stream() as trades:
      async for trade in trades:
        self.filled.set(self.filled() + trade.qty)

  async def shutdown(self, reason: StopReason):
    """Withdraw the quotes."""
    if self.market is not None:
      await self.market.cancel_open_orders()


class Tally(Process[BaseParams]):
  """Counts its attempts in a durable State, failing until the count reaches 3."""

  restart = RestartPolicy(on='error', delay=0.01)
  attempts = State[int](0, durable=True)

  async def run(self):
    self.attempts.set(self.attempts() + 1)
    if self.attempts() < 3:
      raise RuntimeError('again')
    await asyncio.Event().wait()
