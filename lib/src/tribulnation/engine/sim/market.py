"""`SimMarket`: the SDK surface of one simulated perpetual market."""

from typing_extensions import (
  TYPE_CHECKING,
  Any,
  AsyncIterator,
  Callable,
  Mapping,
  Sequence,
  TypeVar,
  cast,
)
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
import asyncio
import uuid

from tribulnation.sdk import OrderNotFound, OrderRejected
from tribulnation.sdk.core import OverflowPolicy, PaginatedResponse
from tribulnation.sdk.impl.accounts import VenueId
from tribulnation.sdk.market import (
  Book,
  Candle,
  CandleInterval,
  Fees,
  FundingPayment,
  FundingRate,
  Hold,
  NextFunding,
  Order,
  OrderResponse,
  OrderState,
  PerpCollateral,
  PerpMarket,
  PerpPosition,
  Rules,
  Settings,
  Trade,
)
from tribulnation.sdk.util import confirm_each, inactive_fill, wait_final

from .faults import CallKind, Effects
from .funding import Funding, between
from .ledger import SimMarketState

if TYPE_CHECKING:
  from .simulator import SimMarkets

T = TypeVar('T')
EXCHANGE = 'perp'
"""The one exchange of every sim account."""


def empty() -> PaginatedResponse[Any]:
  """A paginated answer with no items."""

  async def pages() -> AsyncIterator[Sequence[Any]]:
    yield []

  return PaginatedResponse(pages())


def single(items: Sequence[T], /) -> PaginatedResponse[T]:
  """A paginated answer of one page, `items`."""

  async def pages() -> AsyncIterator[Sequence[T]]:
    yield items

  return PaginatedResponse(pages())


def immediate(order: Order, settings: Settings, /) -> bool:
  """Whether `order` must not rest: a `MARKET`, or a `LIMIT` whose venue settings ask for IOC."""
  options = cast(Mapping[str, Any], settings).values()
  ioc = any(isinstance(o, dict) and o.get('time_in_force') == 'IOC' for o in options)
  return order['type'] == 'MARKET' or (order['type'] == 'LIMIT' and ioc)


@dataclass(eq=False)
class SimMarket(PerpMarket):
  """A simulated perpetual market of one account."""

  sim: 'SimMarkets'
  account: str
  symbol: str

  @property
  def venue_id(self) -> VenueId:
    return self.sim.engine.accounts[self.account].config.venue_id

  @property
  def account_id(self) -> str:
    return self.account

  @property
  def exchange_id(self) -> str:
    return EXCHANGE

  @property
  def market_id(self) -> str:
    return self.symbol

  @property
  def state(self) -> SimMarketState:
    """The market in the matching engine."""
    return self.sim.engine.market(self.id)

  async def call(self, method: str, apply: Callable[[Effects], T], kind: CallKind) -> T:
    """Run a call on this market through the faults."""
    return await self.sim.call(
      apply, account=self.account, market=self.id, method=method, kind=kind
    )

  # Books and rules

  async def depth(self, *, levels: int | None = None, settings: Settings = {}) -> Book:
    return await self.call(
      'depth', lambda _: self.sim.engine.book(self.id, levels=levels), 'read'
    )

  def depth_stream(
    self,
    *,
    levels: int | None = None,
    queue_size: int = 1,
    overflow: OverflowPolicy = 'latest',
    settings: Settings = {},
  ):
    return self.sim.feeds[self.id].depth.subscribe(
      levels=levels, queue_size=queue_size, overflow=overflow
    )

  async def rules(self, *, refetch: bool = False) -> Rules:
    config = self.state.config
    rules = Rules(
      fee_asset=self.sim.engine.accounts[self.account].config.quote,
      tick_size=config.tick_size,
      step_size=config.step_size,
      fixed_min_qty=config.min_qty,
      min_value=config.min_value,
      fees=Fees.symmetric(maker=config.maker_fee, taker=config.taker_fee),
      api=True,
    )
    return await self.call('rules', lambda _: rules, 'read')

  async def fees(self, *, refetch: bool = False) -> Fees:
    config = self.state.config
    fees = Fees.symmetric(maker=config.maker_fee, taker=config.taker_fee)
    return await self.call('fees', lambda _: fees, 'read')

  async def index(self, *, settings: Settings = {}) -> Decimal:
    return await self.call('index', lambda _: self.state.mid, 'read')

  def candles(
    self, interval: CandleInterval, start: datetime, end: datetime
  ) -> PaginatedResponse[Candle]:
    return empty()

  # Account reads

  async def delta(self, *, ttl: timedelta | None = None) -> Decimal:
    return await self.call(
      'delta', lambda e: self.sim.position_at(self.id, lag=e.lag).size, 'read'
    )

  async def position(self, *, ttl: timedelta | None = None) -> PerpPosition:
    return await self.call(
      'position', lambda e: self.sim.position_at(self.id, lag=e.lag), 'read'
    )

  async def perp_position(self, *, ttl: timedelta | None = None) -> PerpPosition:
    return await self.call(
      'perp_position', lambda e: self.sim.position_at(self.id, lag=e.lag), 'read'
    )

  async def collateral(self, *, ttl: timedelta | None = None) -> PerpCollateral:
    return await self.call(
      'collateral', lambda e: self.sim.collateral_at(self.account, lag=e.lag), 'read'
    )

  async def perp_collateral(self, *, ttl: timedelta | None = None) -> PerpCollateral:
    return await self.call(
      'perp_collateral',
      lambda e: self.sim.collateral_at(self.account, lag=e.lag),
      'read',
    )

  async def collateral_id(self) -> str:
    return f'{self.account}:{EXCHANGE}'

  async def leverage(self, *, ttl: timedelta | None = None) -> Decimal:
    leverage = self.state.leverage
    return await self.call('leverage', lambda _: leverage, 'read')

  async def hold(
    self, *, qty: Decimal, price: Decimal, ttl: timedelta | None = None
  ) -> Hold:
    def held(effects: Effects) -> Hold:
      size = self.sim.position_at(self.id, lag=effects.lag).size
      closing = abs(size) if size * qty < 0 else Decimal(0)
      opening = max(abs(qty) - closing, Decimal(0))
      amount = opening * price / self.state.leverage
      return Hold(collateral_id=f'{self.account}:{EXCHANGE}', amount=amount)

    return await self.call('hold', held, 'read')

  @property
  def funding(self) -> Funding:
    """The market's funding in the sim."""
    return self.sim.funding[self.id]

  async def next_funding(self, *, ttl: timedelta | None = None) -> NextFunding:
    return await self.call('next_funding', lambda _: self.funding.next(), 'read')

  def funding_rates(
    self, start: datetime | None = None, end: datetime | None = None
  ) -> PaginatedResponse[FundingRate]:
    return single(between(self.funding.rates, start=start, end=end))

  def funding_payments(
    self, start: datetime, end: datetime
  ) -> PaginatedResponse[FundingPayment]:
    return single(between(self.funding.payments, start=start, end=end))

  # Orders

  def random_client_order_id(self) -> str | None:
    return uuid.uuid4().hex

  async def open_orders(self) -> Sequence[OrderState]:
    return await self.call(
      'open_orders', lambda e: self.sim.orders_at(self.id, lag=e.lag), 'read'
    )

  async def query_order(self, id: str) -> OrderState | None:
    return await self.call(
      'query_order', lambda _: self.sim.engine.query(self.id, id), 'read'
    )

  def trades_history(self, start: datetime, end: datetime) -> PaginatedResponse[Trade]:
    """The account's fills on this market executed in `[start, end)`, oldest first, as one page."""
    fills = self.sim.fills[self.id]
    return single([t for t in fills if t.time is not None and start <= t.time < end])

  def trades_stream(
    self,
    *,
    queue_size: int = 1000,
    overflow: OverflowPolicy = 'fail',
    settings: Settings = {},
  ):
    return self.sim.feeds[self.id].trades.subscribe(
      queue_size=queue_size, overflow=overflow
    )

  def place(
    self, order: Order, settings: Settings, effects: Effects, /
  ) -> OrderResponse:
    """Apply one placement to the matching engine, unless a `reject` fault refuses it; without `reports_fill`, answer the id only."""
    if effects.reject():
      raise OrderRejected('sim: rejected')
    ioc = immediate(order, settings)
    placed = self.sim.engine.place(self.id, order, ioc=ioc, fraction=effects.fraction)
    reports = self.sim.engine.accounts[self.account].config.reports_fill
    return placed if reports else OrderResponse(id=placed.id)

  def replace(
    self, id: str, order: Order, settings: Settings, effects: Effects, /
  ) -> OrderResponse | None:
    """Apply one replace: cancel `id` (gone is fine), then place `order` unless only the cancel landed."""
    try:
      self.sim.engine.cancel(self.id, id)
    except OrderNotFound:
      pass
    if not effects.cancel_only:
      return self.place(order, settings, effects)

  async def place_order(
    self, order: Order, *, settings: Settings = {}, confirm: timedelta | None = None
  ) -> OrderResponse:
    """Place `order`; `confirm` as in `Market.place_order`."""
    response = await self.call(
      'place_order', lambda e: self.place(order, settings, e), 'order'
    )
    return await self.confirmed(order, response, settings, confirm)

  async def place_orders(
    self,
    orders: Sequence[Order],
    *,
    settings: Settings = {},
    confirm: timedelta | None = None,
  ) -> Sequence[OrderResponse | Exception]:
    def apply(effects: Effects) -> list[OrderResponse | Exception]:
      return [attempt(lambda: self.place(order, settings, effects)) for order in orders]

    results = await self.call('place_orders', apply, 'order')
    return await confirm_each(
      orders, results, lambda o, r: self.confirmed(o, r, settings, confirm)
    )

  async def confirmed(
    self,
    order: Order,
    response: OrderResponse,
    settings: Settings,
    confirm: timedelta | None,
    /,
  ) -> OrderResponse:
    """`response` once `order` is final, within `confirm`: an immediate order's reported
    fill is final, else the fill is read back with `query_order`."""
    if response.filled_qty is not None and immediate(order, settings):
      return response
    return await wait_final(response, lambda: inactive_fill(self, response.id), confirm)

  async def cancel_order(self, id: str, *, settings: Settings = {}) -> Any:
    return await self.call(
      'cancel_order', lambda _: self.sim.engine.cancel(self.id, id), 'write'
    )

  async def cancel_orders(self, ids: Sequence[str], *, settings: Settings = {}) -> Any:
    def apply(_: Effects) -> list[None]:
      results = [attempt(lambda: self.sim.engine.cancel(self.id, id)) for id in ids]
      if (
        error := next((r for r in results if isinstance(r, Exception)), None)
      ) is not None:
        raise error
      return [None for _ in ids]

    return await self.call('cancel_orders', apply, 'write')

  async def replace_order(
    self, id: str, order: Order, *, settings: Settings = {}
  ) -> OrderResponse:
    response = await self.call(
      'replace_order', lambda e: self.replace(id, order, settings, e), 'order'
    )
    assert response is not None, 'only a replace that raised applies its cancel alone'
    return response

  async def replace_orders(
    self, orders: Sequence[tuple[str, Order]], *, settings: Settings = {}
  ) -> Sequence[OrderResponse | Exception]:
    def apply(effects: Effects) -> list[OrderResponse | Exception | None]:
      return [
        attempt(lambda: self.replace(id, order, settings, effects))
        for id, order in orders
      ]

    results = await self.call('replace_orders', apply, 'order')
    return [result for result in results if result is not None]

  async def cancel_open_orders(self, *, settings: Settings = {}) -> Any:
    def apply(_: Effects) -> list[str]:
      ids = [order.id for order in self.sim.engine.open_orders(self.id)]
      for id in ids:
        self.sim.engine.cancel(self.id, id)
      return ids

    return await self.call('cancel_open_orders', apply, 'write')


def attempt(fn: Callable[[], T], /) -> T | Exception:
  """`fn()`, or the exception it raised: one result of a batch."""
  try:
    return fn()
  except Exception as exc:
    return exc
