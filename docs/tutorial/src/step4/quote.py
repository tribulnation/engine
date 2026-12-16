"""Tutorial step 4: a second task that reads the first."""

from decimal import Decimal

from tribulnation.engine import BaseParams, Handle, MarketId, Process, State

from mid import Mid, MidParams


class QuoteParams(BaseParams):
  """What a `quote` task is started with."""

  market: MarketId
  """Market to quote."""
  discount: Decimal = Decimal('0.01')
  """How far below the mid to bid, as a fraction (0.01 is 1%)."""


class Quote(Process[QuoteParams]):
  """Follow a market's `mid` task and keep the price to bid in a State."""

  bid = State[Decimal | None](None)
  """The price to bid; `None` until the mid is known."""

  @Handle.require(Mid)
  def source(self) -> tuple[str, MidParams]:
    return self.id, MidParams(market=self.params.market)

  @Process.on(source, Mid.mid)
  async def requote(self, mid: Decimal | None):
    if mid is not None:
      self.bid.set(mid * (1 - self.params.discount))
