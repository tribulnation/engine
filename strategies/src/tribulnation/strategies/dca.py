"""Dollar-cost averaging: buy a fixed notional on fixed clock slots, up to a total."""

from datetime import timedelta
from decimal import Decimal
import asyncio
import time

from typing_extensions import Annotated

from tribulnation.engine import (
  BaseParams,
  MarketId,
  Process,
  RestartPolicy,
  State,
  Unit,
)
from tribulnation.sdk.market import Order


class DcaParams(BaseParams):
  """What to buy, how much, how often, and up to what price."""

  market: MarketId
  order_notional: Annotated[Decimal, Unit(quote='market')]
  """Notional of each buy, in `market`'s quote currency."""
  total_notional: Annotated[Decimal, Unit(quote='market')]
  """Notional to buy in all, in `market`'s quote currency."""
  interval: timedelta
  """Time between buys, on its multiples since 1970-01-01 UTC (daily: 00:00 UTC)."""
  max_price: Annotated[Decimal, Unit(quote='market')]
  """Never pay more than this."""


class Dca(Process[DcaParams], name='dca'):
  """Buy `order_notional` of `market` every `interval`, at most at `max_price`, until `total_notional` is spent.

  An error restarts the task, which waits for the next slot: a slot is bought at most once.
  """

  Params = DcaParams
  restart = RestartPolicy(on='error', delay=60.0)
  spent = State[Decimal](Decimal(0), durable=True)
  """Quote spent, at the ask of each buy. Kept across restarts until the task is purged."""

  async def run(self):
    p = self.params
    market = await self.sdk.market(p.market)
    rules = await market.rules()
    period = p.interval.total_seconds()
    while self.spent() + p.order_notional <= p.total_notional:
      await asyncio.sleep(period - time.time() % period)
      ask = (await market.depth(levels=1)).best_ask.price
      if (qty := rules.notional2qty(p.order_notional, price=ask)) is not None:
        order: Order = {'qty': qty, 'price': p.max_price, 'type': 'MARKET'}
        response = await self.sdk.place_order(
          p.market, order, confirm=timedelta(seconds=5)
        )
        filled = qty if response.filled_qty is None else response.filled_qty
        self.spent.set(self.spent() + filled * ask)
