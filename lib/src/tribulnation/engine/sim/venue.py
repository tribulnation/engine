"""SDK surface of a simulated account: `SimVenue` and its one perpetual `SimExchange`."""

from typing_extensions import TYPE_CHECKING, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta

from tribulnation.sdk.impl.accounts import VenueId
from tribulnation.sdk.market import (
  ExchangeDescription,
  PerpCollateral,
  PerpExchange,
  PerpStats,
  Settings,
  Ticker,
  TradingVenue,
)

from .market import EXCHANGE, SimMarket

if TYPE_CHECKING:
  from .simulator import SimMarkets


@dataclass(eq=False)
class SimExchange(PerpExchange):
  """The perpetual exchange of a simulated account: its markets and their cross-margin pool."""

  sim: 'SimMarkets'
  account: str

  @property
  def venue_id(self) -> VenueId:
    return self.sim.engine.accounts[self.account].config.venue_id

  @property
  def account_id(self) -> str:
    return self.account

  @property
  def exchange_id(self) -> str:
    return EXCHANGE

  async def market(self, market_id: str, /) -> SimMarket:
    return self.sim.market_of(self.account, market_id)

  async def markets(self) -> Sequence[str]:
    return list(self.sim.engine.accounts[self.account].config.markets)

  async def collateral(
    self, market_id: str | None = None, /, *, ttl: timedelta | None = None
  ) -> PerpCollateral:
    return await self.perp_collateral(market_id, ttl=ttl)

  async def perp_collateral(
    self, market_id: str | None = None, /, *, ttl: timedelta | None = None
  ) -> PerpCollateral:
    return await self.sim.call(
      lambda e: self.sim.collateral_at(self.account, lag=e.lag),
      account=self.account,
      market=None,
      method='collateral',
      kind='read',
    )

  async def tickers(
    self,
    markets: Collection[str] | None = None,
    *,
    settings: Settings = {},
    ttl: timedelta | None = None,
  ) -> Mapping[str, Ticker]:
    tickers: dict[str, Ticker] = {}
    for symbol in markets if markets is not None else await self.markets():
      book = self.sim.engine.book(f'{self.account}:{EXCHANGE}:{symbol}', levels=1)
      tickers[symbol] = Ticker(
        bid=book.bids[0].price if book.bids else None,
        ask=book.asks[0].price if book.asks else None,
      )
    return tickers

  async def perp_stats(
    self,
    markets: Collection[str] | None = None,
    *,
    settings: Settings = {},
    ttl: timedelta | None = None,
  ) -> Mapping[str, PerpStats]:
    symbols = markets if markets is not None else await self.markets()
    stats: dict[str, PerpStats] = {}
    for symbol in symbols:
      id = f'{self.account}:{EXCHANGE}:{symbol}'
      mid, funding = self.sim.engine.market(id).mid, self.sim.funding[id].next()
      stats[symbol] = PerpStats(
        index=mid,
        mark=mid,
        funding=funding.rate,
        next_funding_time=funding.time,
        funding_interval=funding.interval,
      )
    return stats


@dataclass(eq=False)
class SimVenue(TradingVenue):
  """A simulated account: one perpetual exchange, `perp` (also the default, `''`)."""

  sim: 'SimMarkets'
  account: str

  @property
  def venue_id(self) -> VenueId:
    return self.sim.engine.accounts[self.account].config.venue_id

  @property
  def account_id(self) -> str:
    return self.account

  async def exchange(self, exchange_id: str, /) -> SimExchange:
    if exchange_id in ('', EXCHANGE):
      return SimExchange(self.sim, self.account)
    else:
      raise ValueError(
        f'sim: {self.account} has no exchange {exchange_id!r}; only {EXCHANGE!r}'
      )

  async def exchanges(self) -> Sequence[ExchangeDescription]:
    return [{'id': EXCHANGE, 'type': 'perp', 'name': 'Simulated perpetuals'}]
