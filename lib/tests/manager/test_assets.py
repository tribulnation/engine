"""Asset picker: the `AssetId` params marker, catalogue asset search and its endpoints."""

from collections.abc import AsyncIterator
from typing_extensions import Any, cast

import pydantic
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.catalogue import Catalogue
from tribulnation.engine import AssetId, BaseParams
from tribulnation.engine.config import EngineConfig
from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.assets import (
  ASSET_ID_FORMAT,
  find_asset,
  listed_bases,
  search_assets,
)
from tribulnation.engine.manager.listings import MarketCatalogue
from tribulnation.engine.runtime import Runtime

ACCOUNTS = EngineConfig.model_validate(
  {
    'accounts': {
      'hl': {'venue': 'hyperliquid'},
      'hl_test': {'venue': 'hyperliquid_testnet'},
      'dydx': {'venue': 'dydx'},
    }
  }
).accounts


def catalogue() -> Catalogue:
  """Bitcoin on both venues, Purr on Hyperliquid only, Ethereum delisted, others untraded,
  and a merged ID."""
  return Catalogue(
    assets={
      'bitcoin': {
        'id': 'bitcoin',
        'display_name': 'Bitcoin',
        'symbol': 'BTC',
        'icon': 'icons/asset/bitcoin.svg',
      },
      'wrapped-bitcoin': {
        'id': 'wrapped-bitcoin',
        'display_name': 'Wrapped Bitcoin',
        'symbol': 'WBTC',
      },
      'binance-coin': {
        'id': 'binance-coin',
        'display_name': 'Binance Coin',
        'symbol': 'BNB',
      },
      'ethereum': {'id': 'ethereum', 'display_name': 'Ethereum', 'symbol': 'ETH'},
      'purr': {'id': 'purr', 'display_name': 'Purr', 'symbol': 'PURR'},
      'usd-coin': {'id': 'usd-coin', 'display_name': 'USD Coin', 'symbol': 'USDC'},
      'old-btc': {
        'id': 'old-btc',
        'display_name': 'Bitcoin (old)',
        'symbol': 'BTC',
        'replaced_by': 'bitcoin',
      },
    },
    platforms={
      'hyperliquid': {'kind': 'dex', 'display_name': 'Hyperliquid'},
      'dydx': {'kind': 'dex', 'display_name': 'dYdX'},
    },
    platforms_order=['hyperliquid', 'dydx'],
    network_translations={},
    asset_translations={},
    spot_instruments={
      'hyperliquid': {
        'PURR/USDC:0': {'exchange': 'spot', 'base': 'purr', 'quote': 'usd-coin'},
      },
    },
    perpetual_instruments={
      'hyperliquid': {
        'BTC': {
          'exchange': '',
          'base': 'bitcoin',
          'quote': 'usd-coin',
          'settlement': 'usd-coin',
        },
        'ETH': {
          'exchange': '',
          'base': 'ethereum',
          'quote': 'usd-coin',
          'settlement': 'usd-coin',
          'delisted': True,
        },
      },
      'dydx': {
        'BTC-USD': {
          'exchange': 'perp',
          'base': 'bitcoin',
          'quote': 'usd-coin',
          'settlement': 'usd-coin',
        },
      },
    },
    debt_instruments={},
    pools={},
    spam={},
  )


class AssetParams(BaseParams):
  """Params with a required and an optional asset."""

  asset: AssetId
  other: AssetId | None = None


@pytest.mark.parametrize('asset', ['bitcoin', 'usd-coin', 'btc', 'pepe_1000', 'a' * 48])
def test_asset_id_accepts_catalogue_shaped_ids(asset: str):
  assert AssetParams(asset=asset).asset == asset


@pytest.mark.parametrize('asset', ['', 'BTC', 'Bitcoin', '-btc', 'hl::BTC', 'a' * 49])
def test_asset_id_rejects_other_text(asset: str):
  with pytest.raises(pydantic.ValidationError, match='catalogue asset ID'):
    AssetParams(asset=asset)


def test_asset_id_marks_json_schema_format():
  props = AssetParams.model_json_schema()['properties']

  assert ASSET_ID_FORMAT == 'asset-id'
  assert props['asset'] == {'type': 'string', 'format': 'asset-id', 'title': 'Asset'}
  assert {'type': 'string', 'format': 'asset-id'} in props['other']['anyOf']


def test_listed_bases_name_the_accounts_trading_each_asset():
  """Active markets only, testnet accounts by their mainnet's; quotes aren't listed."""
  assert listed_bases(ACCOUNTS, catalogue()) == {
    'bitcoin': ['dydx', 'hl', 'hl_test'],
    'purr': ['hl', 'hl_test'],
  }


LISTED = listed_bases(ACCOUNTS, catalogue())
"""The accounts trading each asset of the tiny catalogue"""


def test_search_ranks_exact_then_prefix_then_part():
  found = search_assets(catalogue(), LISTED, query='btc')

  assert [a['id'] for a in found] == ['bitcoin', 'wrapped-bitcoin']
  assert found[0] == {
    'id': 'bitcoin',
    'symbol': 'BTC',
    'name': 'Bitcoin',
    'icon': 'https://catalogue.tribulnation.com/icons/asset/bitcoin.svg',
    'accounts': ['dydx', 'hl', 'hl_test'],
  }
  assert found[1]['accounts'] == []


def test_search_matches_names_and_ids_case_aside():
  assert [a['id'] for a in search_assets(catalogue(), LISTED, query='  Bit ')] == [
    'bitcoin',
    'wrapped-bitcoin',
  ]
  assert [a['id'] for a in search_assets(catalogue(), LISTED, query='usd-')] == [
    'usd-coin'
  ]
  assert search_assets(catalogue(), LISTED, query='nothing') == []


def test_search_ranks_traded_assets_first_among_equal_matches():
  """Bitcoin and Binance Coin both start with `bi`, but only Bitcoin is traded."""
  found = search_assets(catalogue(), LISTED, query='bi')

  assert [a['id'] for a in found] == ['bitcoin', 'binance-coin', 'wrapped-bitcoin']


def test_search_without_a_query_lists_the_traded_assets():
  found = search_assets(catalogue(), LISTED)

  assert [a['id'] for a in found] == ['bitcoin', 'purr']
  assert search_assets(catalogue(), {}) == []


def test_search_keeps_to_the_limit():
  assert len(search_assets(catalogue(), LISTED, query='i', limit=1)) == 1
  assert search_assets(catalogue(), LISTED, query='i', limit=0) == []


def test_find_asset_by_id():
  assert find_asset(catalogue(), LISTED, 'purr') == {
    'id': 'purr',
    'symbol': 'PURR',
    'name': 'Purr',
    'accounts': ['hl', 'hl_test'],
  }
  assert find_asset(catalogue(), LISTED, 'btc') is None


class UnreachableCatalogue(MarketCatalogue):
  """A catalogue whose first download fails."""

  async def load(self) -> Catalogue:
    """Fail as an unreachable site with no cached copy does."""
    raise OSError('no route to host')


@pytest_asyncio.fixture
async def manager(tmp_path) -> AsyncIterator[Manager]:
  """A manager on a runtime whose SDK is never called by the asset endpoints."""
  runtime = Runtime(cast(Any, object()))
  async with Manager(runtime, Store(tmp_path / 'engine.db')) as manager:
    yield manager


async def get(manager: Manager, listings: MarketCatalogue, path: str):
  """GET a path of the manager API serving `listings`."""
  transport = ASGITransport(app=manager_api(manager, markets=listings))
  async with AsyncClient(transport=transport, base_url='http://test') as client:
    return await client.get(path)


@pytest.mark.asyncio
async def test_asset_api_searches_and_finds(manager: Manager):
  listings = MarketCatalogue(ACCOUNTS, catalogue=catalogue())

  search = await get(manager, listings, '/api/assets?q=bit&limit=1')
  traded = await get(manager, listings, '/api/assets')
  one = await get(manager, listings, '/api/assets/bitcoin')
  missing = await get(manager, listings, '/api/assets/btc')
  too_many = await get(manager, listings, '/api/assets?limit=101')

  assert [a['id'] for a in search.json()] == ['bitcoin']
  assert [a['id'] for a in traded.json()] == ['bitcoin', 'purr']
  assert one.json()['accounts'] == ['dydx', 'hl', 'hl_test']
  assert missing.status_code == 404
  assert too_many.status_code == 422


@pytest.mark.asyncio
async def test_asset_api_reports_an_unreachable_catalogue(manager: Manager):
  listings = UnreachableCatalogue(ACCOUNTS)

  search = await get(manager, listings, '/api/assets?q=btc')
  one = await get(manager, listings, '/api/assets/bitcoin')

  assert search.status_code == one.status_code == 503
  assert 'no route to host' in search.json()['detail']
