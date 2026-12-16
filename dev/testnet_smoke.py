"""Exercise the gateway on dYdX and Hyperliquid testnet, optionally placing orders."""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import web
from dotenv import dotenv_values

from tribulnation.engine.gateway.proxy import ProxySDK
from tribulnation.engine.gateway.server import gateway_app
from tribulnation.sdk import MarketSDK
from tribulnation.sdk.impl.accounts import Dydx, Hyperliquid
from tribulnation.sdk.market import PerpMarket, Settings


def testnet_sdk(env_file: Path) -> MarketSDK:
  """Read only explicitly named testnet credentials; never use mainnet defaults."""
  env = dotenv_values(env_file)
  names = (
    'DYDX_TESTNET_MNEMONIC',
    'DYDX_TESTNET_ADDRESS',
    'HYPERLIQUID_TESTNET_PRIVATE_KEY',
    'HYPERLIQUID_TESTNET_ADDRESS',
  )
  credentials = {key: value for key, value in env.items() if value}
  if not all(name in credentials for name in names):
    raise ValueError('The environment file must contain all four testnet credentials')
  return MarketSDK(
    accounts={
      'dydx_test': Dydx(
        venue='dydx_testnet',
        mnemonic=credentials[names[0]],
        address=credentials[names[1]],
      ),
      'hl_test': Hyperliquid(
        venue='hyperliquid_testnet',
        private_key=credentials[names[2]],
        address=credentials[names[3]],
      ),
    }
  )


async def order_roundtrip(market: PerpMarket):
  """Place a small post-only buy, then cancel that exact order even on failure."""
  rules, book = await asyncio.gather(market.rules(), market.depth())
  price = rules.trunc_price(book.best_bid.price * Decimal('0.95'))
  qty = max(rules.min_qty(price), rules.step_size)
  # Keep the smoke trade tiny; never substitute a larger venue minimum silently.
  if qty * price > Decimal(20):
    raise ValueError('The minimum order exceeds the smoke-test notional cap')
  settings: Settings = (
    {'dydx': {'flags': 'LONG_TERM', 'long_term_gtbt': 60}}
    if market.venue_id == 'dydx_test'
    else {}
  )
  response = await market.place_order(
    {'type': 'POST_ONLY', 'price': price, 'qty': qty}, settings=settings
  )
  try:
    for _ in range(15):
      state = await market.query_order(response.id)
      if state is not None:
        if state.filled_qty:
          raise RuntimeError('The post-only smoke order unexpectedly filled')
        break
      await asyncio.sleep(1)
    else:
      raise RuntimeError('The submitted order was not observable')
  finally:
    await market.cancel_order(response.id, settings=settings)
  for _ in range(15):
    state = await market.query_order(response.id)
    if state is None or not state.active:
      return
    await asyncio.sleep(1)
  raise RuntimeError('Cancellation was not observable')


async def check_market(sdk: ProxySDK, market_id: str, *, orders: bool):
  """Check public/private reads and subscriptions through real RPC serialization."""
  market = await sdk.perp_market(market_id)
  exchange_id = ':'.join(market_id.split(':', 2)[:2])
  end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
  calls = (
    ('rules', market.rules),
    ('fees', market.fees),
    ('depth', market.depth),
    ('position', market.perp_position),
    ('collateral', market.perp_collateral),
    ('exchange_collateral', lambda: sdk.collateral(exchange_id)),
    ('available_notional', market.available_notional),
    ('candles', lambda: market.candles('1m', end - timedelta(minutes=5), end).sync()),
    (
      'funding_rates',
      lambda: market.funding_rates(end - timedelta(hours=3), end).sync(),
    ),
    (
      'funding_payments',
      lambda: market.funding_payments(end - timedelta(hours=3), end).sync(),
    ),
    (
      'trades_history',
      lambda: market.trades_history(end - timedelta(hours=1), end).sync(),
    ),
    ('tickers', lambda: sdk.tickers(exchange_id, markets=[market.market_id])),
    ('perp_stats', lambda: sdk.perp_stats(exchange_id, markets=[market.market_id])),
  )
  for name, call in calls:
    await asyncio.wait_for(call(), 30)
    print(market_id, name, 'PASS', flush=True)
  funding = await market.next_funding()
  assert funding.interval.total_seconds() > 0
  assert funding.annualized.is_finite()
  print(market_id, 'next_funding interval', 'PASS', flush=True)
  async with market.depth_stream() as stream:
    book = await asyncio.wait_for(anext(aiter(stream)), 30)
    assert book.bids and book.asks
  print(market_id, 'depth_stream', 'PASS', flush=True)
  async with market.trades_stream() as stream:
    listener = asyncio.ensure_future(anext(aiter(stream)))
    try:
      # No fill is required, but subscription failure must surface.
      await asyncio.sleep(3)
      if listener.done():
        listener.result()
      if orders:
        await asyncio.wait_for(order_roundtrip(market), 60)
        print(market_id, 'place/query/cancel', 'PASS', flush=True)
    finally:
      listener.cancel()
      await asyncio.gather(listener, return_exceptions=True)
  print(market_id, 'trades_stream', 'PASS', flush=True)


async def main(env_file: Path, *, orders: bool):
  """Serve an isolated gateway using the production application lifespan."""
  direct = testnet_sdk(env_file)
  with TemporaryDirectory(prefix='engine-testnet-') as temp:
    runner = web.AppRunner(gateway_app(direct))
    await runner.setup()
    try:
      socket = str(Path(temp) / 'gateway.sock')
      await web.UnixSite(runner, socket).start()
      async with ProxySDK.at('unix://' + socket) as sdk:
        for market in ('dydx_test:perp:BTC-USD', 'hl_test::BTC'):
          await check_market(sdk, market, orders=orders)
        for account in direct.accounts:
          assert await direct.venue(account) is await direct.venue(account)
        print('per-account resource sharing PASS', flush=True)
    finally:
      await runner.cleanup()
    assert not direct.venue_registry.cache
    print('gateway resource cleanup PASS', flush=True)


if __name__ == '__main__':
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument('--env-file', type=Path, required=True)
  parser.add_argument(
    '--orders',
    action='store_true',
    help='Place and cancel one tiny post-only order per testnet venue',
  )
  args = parser.parse_args()
  try:
    asyncio.run(main(args.env_file, orders=args.orders))
  except Exception as error:
    # SDK/native error payloads may contain account material. Keep output sanitized.
    print(f'Testnet smoke failed: {type(error).__name__}', flush=True)
    raise SystemExit(1) from None
