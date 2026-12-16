"""Synthetic processes behind the dashboard's `?mock=1` Graph fixture (`src/lib/graph.fixture.json`).

They are never run: they only declare a graph with the shapes the Graph view draws
(requirements on one task and on a set of tasks, States, a Derived value, a Stream, RPCs,
setup and shutdown, list, mapping and market params). Regenerate the fixture from `ui/`:

  tn engine graph -c fixture/engine.toml -o src/lib/graph.fixture.json
"""

from datetime import timedelta
from decimal import Decimal

from tribulnation.engine import (
  AccountId,
  BaseParams,
  Handle,
  MarketId,
  MarketSpec,
  Process,
  RestartPolicy,
  State,
  Stream,
)


class BookParams(BaseParams):
  """Which market's book to stream."""

  market: MarketId
  """Market whose order book to stream."""
  levels: int = 10
  """Price levels kept per side."""


class DepthListener(Process[BookParams], name='depth-listener'):
  """Stream one market's order book and keep its top levels."""

  Params = BookParams
  restart = RestartPolicy(on='error', delay=1.0)
  live = State[bool](False)
  """Whether the book stream is connected and current."""
  depth = State[dict[str, str]]({}, ui=False)
  """Size within 10 bps of the mid, per side."""

  async def run(self): ...


class VenueParams(BaseParams):
  """Which venue to watch."""

  market: MarketId
  """A market of the venue, polled for its time."""


class VenueStatus(Process[VenueParams], name='venue-status'):
  """Poll a venue and keep whether it answers, and how fast."""

  Params = VenueParams
  restart = RestartPolicy(on='error', delay=5.0)
  live = State[bool](False)
  """Whether the venue answered the last poll."""
  updated = State[str | None](None)
  """When the venue last answered."""
  latency = State[float | None](None)
  """Seconds the last poll took."""

  async def run(self): ...


class AccountParams(BaseParams):
  """Which account to track."""

  account: AccountId
  """Account whose balances to keep."""
  poll_interval: timedelta = timedelta(seconds=5)
  """Time between balance reads."""


class Account(Process[AccountParams], name='account'):
  """Keep an account's balances, and what open orders hold of them."""

  Params = AccountParams
  restart = RestartPolicy(on='error', delay=2.0)
  balances = State[dict[str, str]]({})
  """Balance per collateral."""
  held = State[dict[str, str]]({})
  """Balance held by open orders, per collateral."""
  free = State[dict[str, str]]({})
  """Balance not held, per collateral."""

  @Process.rpc
  async def hold(self, collateral: str, amount: Decimal) -> bool:
    """Hold `amount` of `collateral` for an order; `False` if it isn't free."""
    return False


class OrdersParams(BaseParams):
  """Which market to place on, and its position limits."""

  market: MarketSpec
  """Market to place orders on."""
  max_long: Decimal = Decimal(0)
  """Largest long position, in asset units."""
  max_short: Decimal = Decimal(0)
  """Largest short position, in asset units."""


class Orders(Process[OrdersParams], name='orders'):
  """Place and cancel every order on one market, within its position limits."""

  Params = OrdersParams
  restart = RestartPolicy(on='error', delay=1.0, backoff=2, max_delay=30)
  ready = State[bool](False)
  """Whether the position is known and orders may be placed."""
  position = State[str]('0')
  """Signed position, in asset units."""
  orders = State[list[dict[str, str]]]([])
  """Open orders."""
  inflight = State[dict[str, str]]({})
  """Quantity sent and not yet confirmed, per side."""
  room = State[dict[str, str]]({})
  """Quantity that may still be added within the limits, per side."""
  fills = Stream[dict[str, str]](ui=True)
  """Every fill on the market."""

  @Handle.require(Account)
  def account(self) -> str:
    return self.params.market.market.split(':')[0]

  async def setup(self):
    """Read the market's rules and the current position; then `ready`."""

  async def shutdown(self, reason):
    """Cancel every open order."""

  @Process.rpc
  async def place(self, side: str, price: Decimal, qty: Decimal) -> str:
    """Place a limit order; its client order id."""
    return ''

  @Process.rpc
  async def cancel(self, client_id: str) -> bool:
    """Cancel an order; `False` if it was no longer open."""
    return False


class AllocatorParams(BaseParams):
  """Which markets to allocate across."""

  markets: list[MarketSpec]
  """Markets to allocate across; ties go to the one listed first."""
  max_stream_age: float = 1.0
  """Seconds after which a market's book, or its venue's status, is stale."""
  stream_ages: dict[AccountId, float] = {}
  """`max_stream_age` per account, for venues whose feeds are slower or faster."""


class Allocator(Process[AllocatorParams], name='allocator'):
  """Split order capacity across several markets of one asset, by price and room."""

  Params = AllocatorParams
  restart = RestartPolicy(on='error', delay=1.0, backoff=2, max_delay=30)
  ready = State[bool](False)
  """Whether every market's rules are loaded."""
  capacity = State[dict[str, dict[str, str]]]({})
  """Room per market and side."""
  allotments = State[dict[str, dict[str, str]]]({})
  """Capacity allotted per strategy and side."""
  routes = State[int](0)
  """Orders routed since start."""
  pending = State[str]('0')
  """Quantity routed and not yet filled or cancelled."""

  @Handle.require_all(DepthListener)
  def books(self) -> dict[str, BookParams]:
    return {s.market: BookParams(market=s.market) for s in self.params.markets}

  @Handle.require_all(Orders)
  def orders(self) -> set[str]:
    return {s.market for s in self.params.markets}

  @Handle.require_all(VenueStatus)
  def venues(self) -> set[str]:
    return {s.market.split(':')[0] for s in self.params.markets}

  @Handle.require_all(Account)
  def accounts(self) -> set[str]:
    return {s.market.split(':')[0] for s in self.params.markets}

  async def setup(self):
    """Load every market's rules and fees; then `ready`."""

  @Process.derived
  def utilization(self) -> str:
    """Share of the capacity allotted."""
    return '0'

  @Process.rpc
  async def route(self, side: str, qty: Decimal) -> dict[str, str]:
    """Split `qty` across the markets; the quantity per market."""
    return {}


class MakerParams(BaseParams):
  """Where to quote, and how wide."""

  market: MarketSpec
  """Market to quote on."""
  allocator: str = 'btc'
  """Allocator that hedges the fills."""
  spread_bps: Decimal = Decimal(10)
  """Distance of each quote from the mid, in basis points."""
  qty: Decimal = Decimal('0.01')
  """Size of each quote."""


class MarketMaker(Process[MakerParams], name='market-maker'):
  """Quote both sides of one market around the mid, and hedge fills through an allocator."""

  Params = MakerParams
  restart = RestartPolicy(on='error', delay=2.0)
  unhedged = State[str]('0')
  """Filled quantity not yet hedged."""

  @Handle.require(Orders)
  def orders(self) -> str:
    return self.params.market.market

  @Handle.require(Allocator, when=Allocator.ready)
  def allocator(self) -> str:
    return self.params.allocator

  async def shutdown(self, reason):
    """Withdraw both quotes."""


class TwapParams(BaseParams):
  """What to trade, and over how long."""

  market: MarketSpec
  """Market to trade on."""
  allocator: str = 'btc'
  """Allocator that splits each slice."""
  qty: Decimal
  """Total signed quantity to trade."""
  duration: timedelta = timedelta(hours=1)
  """Time to spread the quantity over."""


class Twap(Process[TwapParams], name='twap'):
  """Trade a quantity in equal slices over a period."""

  Params = TwapParams
  restart = RestartPolicy(on='error', delay=5.0)
  done = State[str]('0')
  """Quantity traded so far."""

  @Handle.require(Orders)
  def orders(self) -> str:
    return self.params.market.market

  @Handle.require(Allocator, when=Allocator.ready)
  def allocator(self) -> str:
    return self.params.allocator

  async def run(self): ...


class GridParams(BaseParams):
  """Which allocator to trade through, and the grid's levels."""

  allocator: str = 'btc'
  """Allocator whose markets the grid trades on."""
  levels: list[Decimal] = []
  """Prices of the grid's levels."""
  interval: float = 1.0
  """Seconds between checks of the levels."""


class Grid(Process[GridParams], name='grid'):
  """Buy at each level below the price and sell at each level above it."""

  Params = GridParams
  restart = RestartPolicy(on='error', delay=5.0)
  net = State[str]('0')
  """Net quantity bought across the levels."""
  filled = State[int](0)
  """Levels filled since start."""

  @Handle.require(Allocator, when=Allocator.ready)
  def allocator(self) -> str:
    return self.params.allocator

  async def run(self): ...
