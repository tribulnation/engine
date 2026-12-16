"""Matching engine of the simulated venue: resting orders, IOCs, fills and the event log."""

from typing_extensions import Callable, Mapping, NoReturn
from datetime import datetime, timezone
from decimal import Decimal
import random
import time

from tribulnation.sdk import OrderNotFound, OrderRejected
from tribulnation.sdk.market import Book, Order, OrderResponse, OrderState
from tribulnation.sdk.market import PerpCollateral, PerpPosition

from .book import CrowdBook, Level, Side, floor_to, merged
from .config import SimConfig
from .events import Cancelled, Event, Fill, Placed, Rejected, RuleViolation, SelfTrade
from .ledger import (
  AccountState,
  Ledger,
  RestingOrder,
  SimMarketState,
  opening_margin,
  pool,
)

FINISHED_KEPT = 1000
"""Finished orders `query_order` still answers for, per market"""


class Exchange:
  """The matching engine and ledger behind every simulated market.

  Synchronous and free of I/O: the venue adapters apply calls to it, after or
  around faults, and listen to its events to feed the streams.
  """

  def __init__(self, config: SimConfig, *, rng: random.Random):
    self.rng = rng
    self.events: list[Event] = []
    self.listeners: list[Callable[[Event], None]] = []
    self.accounts: dict[str, AccountState] = {}
    self.markets: dict[str, SimMarketState] = {}
    self.assets = {id: asset.price for id, asset in config.assets.items()}
    """Latest mid per asset."""
    self.orders = 0
    self.trades = 0
    for account_id, account in config.accounts.items():
      state = AccountState(id=account_id, config=account, cash=account.balance)
      self.accounts[account_id] = state
      for symbol, market in account.markets.items():
        market_id = f'{account_id}:perp:{symbol}'
        self.markets[market_id] = SimMarketState(
          id=market_id,
          account=account_id,
          config=market,
          crowd=CrowdBook(market),
          basis=market.basis,
          ledger=Ledger(size=market.position, entry=self.assets[market.asset]),
          leverage=account.leverage,
        )
        state.markets.append(market_id)
    self.tick(self.assets)

  def record(self, event: Event, /):
    """Append `event` to the log and tell the listeners."""
    self.events.append(event)
    for listener in self.listeners:
      listener(event)

  def market(self, id: str, /) -> SimMarketState:
    """A market by id.

    Raises:
      ValueError: No such market.
    """
    if (market := self.markets.get(id)) is not None:
      return market
    else:
      raise ValueError(f'sim: unknown market {id!r}')

  # Prices

  def tick(self, mids: Mapping[str, Decimal], /):
    """Regenerate every crowd around its asset's new mid, then fill resting orders it reached."""
    self.assets.update(mids)
    for market in self.markets.values():
      config = market.config
      noise = Decimal(self.rng.gauss(0, float(config.basis_noise)))
      mid = self.assets[config.asset] * (1 + market.basis + noise)
      market.crowd.regenerate(mid, self.rng)
      self.cross(market)

  def cross(self, market: SimMarketState, /):
    """Fill resting orders the crowd went through (completely) or touched (`touch_fill` of them)."""
    for order in list(market.orders.values()):
      if (best := market.crowd.best(-order.side)) is not None:
        gap = order.side * (order.price - best)
        if gap > 0:
          self.fill(market, order, qty=order.remaining, price=order.price, maker=True)
        elif gap == 0:
          step = market.config.step_size
          share = floor_to(order.remaining * market.config.touch_fill, step)
          qty = min(order.remaining, max(share, step))
          self.fill(market, order, qty=qty, price=order.price, maker=True)
          for level in market.crowd.side(-order.side):
            if order.side * (order.price - level.price) >= 0:
              level.qty = Decimal(0)
      if order.remaining <= 0:
        self.finish(market, order)

  # Orders

  def place(
    self,
    market_id: str,
    order: Order,
    *,
    ioc: bool = False,
    fraction: Decimal | None = None,
  ) -> OrderResponse:
    """Accept, match and rest (or cancel the rest of) `order`.

    Args:
      ioc: Treat a `LIMIT` as immediate-or-cancel; a `MARKET` always is.
      fraction: Share of its size an immediate order may fill at most (the
        `partial` fault); resting orders ignore it.

    Raises:
      OrderRejected: Rules, post-only crossing or margin refused it.
    """
    market = self.market(market_id)
    qty, price = Decimal(order['qty']), Decimal(order['price'])
    client_id = order.get('client_order_id')
    side: Side = 1 if qty > 0 else -1
    size, kind = abs(qty), order['type']
    immediate = kind == 'MARKET' or ioc
    if (rule := self.violation(market, price=price, size=size)) is not None:
      self.record(
        RuleViolation(
          time=time.monotonic(),
          account=market.account,
          market=market.id,
          client_id=client_id,
          rule=rule,
        )
      )
      self.reject(market, client_id, rule)
    elif kind == 'POST_ONLY' and self.crosses(market, side=side, price=price):
      self.reject(market, client_id, 'post-only order would cross')
    elif 0 < (need := opening_margin(market, side=side, size=size, price=price)) and (
      need > self.free(market.account)
    ):
      self.reject(market, client_id, 'insufficient margin')
    self.orders += 1
    placed = RestingOrder(
      id=f'{market.account}-{self.orders}',
      account=market.account,
      market=market.id,
      client_id=client_id,
      side=side,
      price=price,
      qty=size,
      type=kind,
    )
    self.record(
      Placed(
        time=time.monotonic(),
        account=market.account,
        market=market.id,
        order_id=placed.id,
        client_id=client_id,
        side=side,
        price=price,
        qty=size,
        type=kind,
        ioc=immediate,
      )
    )
    if immediate and fraction is not None:
      limit = floor_to(size * fraction, market.config.step_size)
    else:
      limit = size
    self.take(market, placed, qty=limit)
    if placed.remaining > 0 and not immediate:
      market.orders[placed.id] = placed
    else:
      self.finish(market, placed)
    return OrderResponse(id=placed.id, filled_qty=placed.filled)

  def cancel(self, market_id: str, order_id: str):
    """Cancel an active order.

    Raises:
      OrderNotFound: It isn't active (filled, cancelled or never placed).
    """
    market = self.market(market_id)
    if (order := market.orders.get(order_id)) is not None:
      self.finish(market, order)
    else:
      raise OrderNotFound(f'sim: order {order_id} is not active on {market_id}')

  def reject(
    self, market: SimMarketState, client_id: str | None, reason: str
  ) -> NoReturn:
    """Record and raise a rejection."""
    self.record(
      Rejected(
        time=time.monotonic(),
        account=market.account,
        market=market.id,
        client_id=client_id,
        reason=reason,
      )
    )
    raise OrderRejected(f'sim: {reason}')

  def violation(
    self, market: SimMarketState, *, price: Decimal, size: Decimal
  ) -> str | None:
    """The first market rule the order breaks, if any."""
    config = market.config
    if size <= 0:
      return 'qty must not be zero'
    elif price <= 0:
      return f'price {price} must be positive'
    elif price % config.tick_size != 0:
      return f'price {price} is not a multiple of the tick {config.tick_size}'
    elif size % config.step_size != 0:
      return f'qty {size} is not a multiple of the step {config.step_size}'
    elif size < config.min_qty:
      return f'qty {size} is below the minimum {config.min_qty}'
    elif config.min_value is not None and size * price < config.min_value:
      return f'value {size * price} is below the minimum {config.min_value}'

  def crosses(self, market: SimMarketState, *, side: Side, price: Decimal) -> bool:
    """Whether an order at `price` would match the crowd or a resting order."""
    best = market.crowd.best(-side)
    opposite = [o.price for o in market.orders.values() if o.side == -side]
    prices = [*opposite, *([] if best is None else [best])]
    return any(side * (price - other) >= 0 for other in prices)

  def take(self, market: SimMarketState, taker: RestingOrder, *, qty: Decimal):
    """Match `taker` against the opposite side up to its price: resting orders first at a price, by time, then the crowd.

    Our orders are taken to be ahead of the crowd at their level, so an IOC
    whose limit reaches one of its account's own orders trades with it (a
    `SelfTrade`) however much crowd size shares the level.
    """
    side = taker.side
    makers: list[tuple[Decimal, int, Level | RestingOrder]] = [
      (o.price, i, o) for i, o in enumerate(market.orders.values()) if o.side == -side
    ]
    offset = len(makers)
    makers += [
      (level.price, offset + i, level)
      for i, level in enumerate(market.crowd.side(-side))
    ]
    makers.sort(key=lambda entry: (side * entry[0], entry[1]))
    left = qty
    for price, _, maker in makers:
      if left > 0 and side * (taker.price - price) >= 0:
        available = maker.qty if isinstance(maker, Level) else maker.remaining
        if (q := min(left, available)) > 0:
          left -= q
          if isinstance(maker, Level):
            maker.qty -= q
            self.fill(market, taker, qty=q, price=price, maker=False)
          else:
            self.fill(
              market, taker, qty=q, price=price, maker=False, counterparty=maker.account
            )
            self.fill(
              market, maker, qty=q, price=price, maker=True, counterparty=taker.account
            )
            if maker.account == taker.account:
              self.record(
                SelfTrade(
                  time=time.monotonic(),
                  account=taker.account,
                  market=market.id,
                  taker_order=taker.id,
                  maker_order=maker.id,
                  qty=q,
                  price=price,
                )
              )
            if maker.remaining <= 0:
              self.finish(market, maker)

  def fill(
    self,
    market: SimMarketState,
    order: RestingOrder,
    *,
    qty: Decimal,
    price: Decimal,
    maker: bool,
    counterparty: str | None = None,
  ):
    """Execute `qty` of `order` at `price`: position, cash, fees and the `Fill` event."""
    config = market.config
    fee = price * qty * (config.maker_fee if maker else config.taker_fee)
    order.filled += qty
    realized = market.ledger.apply(order.side * qty, price)
    self.accounts[market.account].cash += realized - fee
    self.trades += 1
    self.record(
      Fill(
        time=time.monotonic(),
        executed=datetime.now(timezone.utc),
        trade_id=f't{self.trades}',
        account=market.account,
        market=market.id,
        order_id=order.id,
        client_id=order.client_id,
        side=order.side,
        qty=qty,
        price=price,
        maker=maker,
        fee=fee,
        counterparty=counterparty,
        position=market.ledger.size,
      )
    )

  def finish(self, market: SimMarketState, order: RestingOrder, /):
    """Take `order` off the book; a remainder is recorded as cancelled."""
    market.orders.pop(order.id, None)
    if order.remaining > 0:
      self.record(
        Cancelled(
          time=time.monotonic(),
          account=order.account,
          market=market.id,
          order_id=order.id,
          client_id=order.client_id,
          remaining=order.remaining,
        )
      )
    market.finished[order.id] = order.state(active=False)
    while len(market.finished) > FINISHED_KEPT:
      market.finished.popitem(last=False)

  # Reads

  def open_orders(self, market_id: str, /) -> list[OrderState]:
    """Active orders of a market."""
    return [o.state(active=True) for o in self.market(market_id).orders.values()]

  def query(self, market_id: str, order_id: str, /) -> OrderState | None:
    """An active or recently finished order."""
    market = self.market(market_id)
    if (order := market.orders.get(order_id)) is not None:
      return order.state(active=True)
    else:
      return market.finished.get(order_id)

  def position(self, market_id: str, /) -> PerpPosition:
    """The position of a market."""
    ledger = self.market(market_id).ledger
    return PerpPosition(size=ledger.size, entry_price=ledger.entry)

  def book(self, market_id: str, /, *, levels: int | None = None) -> Book:
    """The merged public book of a market."""
    market = self.market(market_id)
    now = datetime.now(timezone.utc)
    return merged(market.crowd, market.quotes(), time=now, levels=levels)

  def set_position(self, market_id: str, size: Decimal, /):
    """Set a position outright, entered at the mid (for scenario setup)."""
    market = self.market(market_id)
    market.ledger = Ledger(size=size, entry=market.mid if size else Decimal(0))

  # Margin

  def collateral(self, account_id: str, /) -> PerpCollateral:
    """The account's cross-margin pool, marked at each market's mid."""
    account = self.accounts[account_id]
    return pool(account, [self.markets[id] for id in account.markets])

  def free(self, account_id: str, /) -> Decimal:
    """Free collateral of the account's pool."""
    return self.collateral(account_id).free_collateral
