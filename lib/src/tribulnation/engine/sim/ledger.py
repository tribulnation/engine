"""State of the simulated venue's markets and accounts: resting orders, positions and margin."""

from typing_extensions import Any, Mapping
from collections import OrderedDict
from dataclasses import dataclass, field
from decimal import Decimal

from tribulnation.sdk.market import OrderState, PerpCollateral

from .book import CrowdBook, Quote, Side
from .config import BOOK_FIELDS, AccountConfig, MarketConfig
from .events import OrderType


@dataclass(eq=False)
class RestingOrder:
  """An order on the book, or one being matched."""

  id: str
  account: str
  market: str
  client_id: str | None
  side: Side
  price: Decimal
  qty: Decimal
  """Unsigned original size."""
  type: OrderType
  filled: Decimal = Decimal(0)
  """Unsigned."""

  @property
  def remaining(self) -> Decimal:
    """Unsigned size left."""
    return self.qty - self.filled

  def state(self, *, active: bool) -> OrderState:
    """As `open_orders`/`query_order` report it."""
    return OrderState(
      id=self.id,
      price=self.price,
      qty=self.side * self.qty,
      filled_qty=self.side * self.filled if self.filled else Decimal(0),
      active=active,
    )


@dataclass
class Ledger:
  """A position with its average entry price."""

  size: Decimal = Decimal(0)
  entry: Decimal = Decimal(0)

  def apply(self, qty: Decimal, price: Decimal) -> Decimal:
    """Add signed `qty` at `price`; returns the realized PnL."""
    if self.size == 0 or (self.size > 0) == (qty > 0):
      total = abs(self.size) + abs(qty)
      self.entry = (abs(self.size) * self.entry + abs(qty) * price) / total
      self.size += qty
      return Decimal(0)
    else:
      closed = min(abs(qty), abs(self.size))
      realized = closed * (price - self.entry) * (1 if self.size > 0 else -1)
      self.size += qty
      if self.size == 0:
        self.entry = Decimal(0)
      elif (self.size > 0) == (qty > 0):
        self.entry = price
      return realized


@dataclass(eq=False)
class SimMarketState:
  """One market: the crowd, the account's resting orders and its position."""

  id: str
  account: str
  config: MarketConfig
  crowd: CrowdBook
  basis: Decimal
  orders: dict[str, RestingOrder] = field(default_factory=dict[str, RestingOrder])
  """Active orders, in placement order."""
  finished: 'OrderedDict[str, OrderState]' = field(
    default_factory=OrderedDict[str, OrderState]
  )
  ledger: Ledger = field(default_factory=Ledger)
  leverage: Decimal = Decimal(1)
  """The account's leverage."""

  @property
  def mid(self) -> Decimal:
    """The market mid of the latest regeneration."""
    assert self.crowd.mid is not None, 'regenerated at construction'
    return self.crowd.mid

  def configure(self, changes: Mapping[str, Any], /):
    """Change crowd settings (`config.BOOK_FIELDS`) from the next regeneration; `basis` also moves the current basis.

    Raises:
      ValueError: A field outside `BOOK_FIELDS`, or an invalid value; nothing changed.
    """
    if refused := sorted(set(changes) - set(BOOK_FIELDS)):
      raise ValueError(f"sim: {', '.join(refused)} can't change while running")
    config = MarketConfig.model_validate(self.config.model_dump() | dict(changes))
    self.config = self.crowd.config = config
    if 'basis' in changes:
      self.basis = config.basis

  def quotes(self) -> list[Quote]:
    """Resting orders as the merged book sees them."""
    return [Quote(o.side, o.price, o.remaining) for o in self.orders.values()]


@dataclass(eq=False)
class AccountState:
  """One account's cross-margin pool."""

  id: str
  config: AccountConfig
  cash: Decimal
  """Balance plus realized PnL minus fees."""
  markets: list[str] = field(default_factory=list[str])

  @property
  def leverage(self) -> Decimal:
    """Leverage of every market of the account."""
    return self.config.leverage


def pool(account: AccountState, markets: list[SimMarketState], /) -> PerpCollateral:
  """The account's cross-margin pool over its `markets`, marked at each market's mid.

  Free collateral is equity less the initial margin of positions and what the
  opening part of resting orders holds.
  """
  leverage = account.leverage
  unrealized = sum(
    (m.ledger.size * (m.mid - m.ledger.entry) for m in markets), Decimal(0)
  )
  margin = sum((abs(m.ledger.size) * m.mid for m in markets), Decimal(0)) / leverage
  held = sum((resting_hold(m) for m in markets), Decimal(0)) / leverage
  equity = account.cash + unrealized
  return PerpCollateral(
    equity=equity,
    free_collateral=equity - margin - held,
    initial_margin=margin,
    maintenance_margin=margin / 2,
    leverage=leverage,
    margin_mode='cross',
  )


def resting_hold(market: SimMarketState, /) -> Decimal:
  """Notional of the opening part of the market's resting orders, per side pro rata."""
  notional = Decimal(0)
  for side in (1, -1):
    orders = [o for o in market.orders.values() if o.side == side]
    total = sum((o.remaining for o in orders), Decimal(0))
    if total > 0:
      opening = max(total - max(-side * market.ledger.size, Decimal(0)), Decimal(0))
      value = sum((o.remaining * o.price for o in orders), Decimal(0))
      notional += value * opening / total
  return notional


def opening_margin(
  market: SimMarketState, *, side: Side, size: Decimal, price: Decimal
) -> Decimal:
  """Collateral the opening part of a new order needs, after what resting orders on its side already close."""
  resting = sum(
    (o.remaining for o in market.orders.values() if o.side == side), Decimal(0)
  )
  closable = max(-side * market.ledger.size - resting, Decimal(0))
  opening = max(size - closable, Decimal(0))
  return opening * price / market.leverage
