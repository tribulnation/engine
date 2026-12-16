"""Tutorial step 5: rest a real bid, restart after an error and cancel on the way out."""

from decimal import Decimal

from tribulnation.engine import (
  BaseParams,
  Handle,
  MarketId,
  Process,
  RestartPolicy,
  State,
  StopReason,
)

from mid import Mid, MidParams


class QuoteParams(BaseParams):
  """What a `quote` task is started with."""

  market: MarketId
  """Market to bid in."""
  discount: Decimal = Decimal('0.01')
  """How far below the mid to bid, as a fraction (0.01 is 1%)."""
  qty: Decimal = Decimal('0.01')
  """Size of the bid, in the market's base asset."""


class Quote(Process[QuoteParams]):
  """Keep one bid resting below the mid of a market."""

  restart = RestartPolicy(on='error', delay=2.0)
  bid = State[Decimal | None](None)
  """The price of the resting bid; `None` while there is none."""

  @Handle.require(Mid)
  def source(self) -> tuple[str, MidParams]:
    return self.id, MidParams(market=self.params.market)

  async def setup(self):
    self.market = await self.sdk.market(self.params.market)
    self.rules = await self.market.rules()
    await self.market.cancel_open_orders()

  @Process.on(source, Mid.mid)
  async def requote(self, mid: Decimal | None):
    if mid is None:
      return
    price = self.rules.trunc_price(mid * (1 - self.params.discount))
    await self.market.cancel_open_orders()
    await self.market.place_order(
      {'qty': self.params.qty, 'price': price, 'type': 'POST_ONLY'}
    )
    self.bid.set(price)
    self.log.info('bid %s at %s', self.params.qty, price)

  async def shutdown(self, reason: StopReason):
    market = await self.sdk.market(self.params.market)
    await market.cancel_open_orders()
    self.log.info('cancelled the bid (%s)', reason)
