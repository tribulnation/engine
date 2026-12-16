"""Market picker: the `AccountId`, `ExchangeId`, `MarketId` and `MarketSpec` params
markers, catalogue listings and their endpoints."""

from collections.abc import AsyncIterator
from decimal import Decimal
from typing_extensions import Any, cast

import pydantic
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tribulnation.catalogue import Catalogue
from tribulnation.engine import AccountId, BaseParams, ExchangeId, MarketId, MarketSpec
from tribulnation.engine.config import EngineConfig
from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager import markets
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.listings import MarketCatalogue
from tribulnation.engine.manager.markets import (
  connector_installed,
  connector_module,
  mainnet_venue,
  market_accounts,
  market_listing,
  sdk_accounts,
)
from tribulnation.engine.runtime import Runtime

ACCOUNTS = EngineConfig.model_validate(
  {
    'accounts': {
      'hl': {'venue': 'hyperliquid'},
      'hl_test': {'venue': 'hyperliquid_testnet'},
      'dydx': {'venue': 'dydx'},
      'eth': {'venue': 'ethereum'},
    }
  }
).accounts


def catalogue() -> Catalogue:
  """A tiny catalogue with Hyperliquid spot, perps and a HIP-3 dex."""
  return Catalogue(
    assets={
      'bitcoin': {
        'id': 'bitcoin',
        'display_name': 'Bitcoin',
        'symbol': 'BTC',
        'icon': 'icons/asset/bitcoin.svg',
      },
      'usd-coin': {'id': 'usd-coin', 'display_name': 'USD Coin', 'symbol': 'USDC'},
      'purr': {'id': 'purr', 'display_name': 'Purr', 'symbol': 'PURR'},
    },
    platforms={
      'hyperliquid': {
        'kind': 'dex',
        'display_name': 'Hyperliquid',
        'icon': 'icons/asset/hyperliquid.svg',
      },
      'dydx': {'kind': 'dex', 'display_name': 'dYdX'},
      'ethereum': {'kind': 'blockchain', 'display_name': 'Ethereum'},
    },
    platforms_order=['hyperliquid', 'dydx', 'ethereum'],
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
          'url': 'https://app.hyperliquid.xyz/trade/BTC',
        },
        'PURR': {
          'exchange': '',
          'base': 'purr',
          'quote': 'usd-coin',
          'settlement': 'usd-coin',
        },
        'kPURR': {
          'exchange': '',
          'base': 'purr',
          'quote': 'usd-coin',
          'settlement': 'usd-coin',
          'multiplier': Decimal(1000),
        },
        'OLD': {
          'exchange': '',
          'base': 'old',
          'quote': 'usd-coin',
          'settlement': 'usd-coin',
          'delisted': True,
        },
        'xyz:BTC': {
          'exchange': 'xyz',
          'base': 'bitcoin',
          'quote': 'usd-coin',
          'settlement': 'usd-coin',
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


class MarketParams(BaseParams):
  """Params with a required and an optional market."""

  maker: MarketId
  hedger: MarketId | None = None


@pytest.mark.parametrize(
  'market', ['hl::BTC', 'aster:perp:ETHUSDT', 'hl:spot:PURR/USDC:0']
)
def test_market_id_accepts_qualified_ids(market: str):
  assert MarketParams(maker=market).maker == market


@pytest.mark.parametrize('market', ['BTC', 'hl:BTC', ':perp:BTC', 'hl:perp:'])
def test_market_id_rejects_unqualified_ids(market: str):
  with pytest.raises(pydantic.ValidationError, match='<account_id>:<exchange_id>'):
    MarketParams(maker=market)


def test_market_id_marks_json_schema_format():
  props = MarketParams.model_json_schema()['properties']

  assert props['maker'] == {'type': 'string', 'format': 'market-id', 'title': 'Maker'}
  assert {'type': 'string', 'format': 'market-id'} in props['hedger']['anyOf']


class SpecParams(BaseParams):
  """Params with `MarketSpec`s alone and in containers."""

  hedge: MarketSpec
  fallback: MarketSpec | None = None
  hedges: set[MarketSpec] = set()
  by_name: dict[str, MarketSpec] = {}


def test_market_spec_defaults_the_multiplier_to_one():
  spec = MarketSpec(market='hl::BTC')

  assert spec.multiplier == Decimal(1)


@pytest.mark.parametrize('multiplier', [0, -1, '-0.5'])
def test_market_spec_rejects_non_positive_multipliers(multiplier: object):
  with pytest.raises(pydantic.ValidationError, match='greater than 0'):
    MarketSpec.model_validate({'market': 'hl::kPEPE', 'multiplier': multiplier})


def test_market_spec_rejects_unqualified_market_ids():
  with pytest.raises(pydantic.ValidationError, match='<account_id>:<exchange_id>'):
    MarketSpec.model_validate({'market': 'kPEPE', 'multiplier': 1000})


def test_market_spec_accepts_a_plain_market_id():
  params = SpecParams.model_validate({'hedge': 'hl::BTC', 'hedges': ['hl::ETH']})

  assert params.hedge == MarketSpec(market='hl::BTC')
  assert params.hedges == {MarketSpec(market='hl::ETH')}
  assert params == SpecParams.model_validate({
    'hedge': {'market': 'hl::BTC', 'multiplier': '1'},
    'hedges': [{'market': 'hl::ETH'}],
  })
  with pytest.raises(pydantic.ValidationError, match='<account_id>:<exchange_id>'):
    MarketSpec.model_validate('BTC')


def test_market_spec_is_frozen_and_hashable():
  spec = MarketSpec(market='hl::kPEPE', multiplier=Decimal(1000))

  with pytest.raises(pydantic.ValidationError, match='frozen'):
    spec.multiplier = Decimal(1)  # pyright: ignore[reportAttributeAccessIssue]
  same = MarketSpec.model_validate({'market': 'hl::kPEPE', 'multiplier': '1000.0'})
  assert {spec, same} == {spec}


@pytest.mark.parametrize(
  ('market', 'account', 'exchange'),
  [
    ('hl::BTC', 'hl', 'hl:'),
    ('dydx:perp:BTC-USD', 'dydx', 'dydx:perp'),
    ('hl:spot:PURR/USDC:0', 'hl', 'hl:spot'),
  ],
)
def test_market_spec_exposes_account_and_exchange(
  market: str, account: str, exchange: str
):
  """`account` is the first segment; `exchange` the qualified `<account>:<exchange>`."""
  spec = MarketSpec.model_validate(market)

  assert spec.account == account
  assert spec.exchange == exchange
  assert 'account' not in spec.model_dump()
  assert 'exchange' not in spec.model_dump()


def test_market_spec_round_trips_through_json():
  params = SpecParams(
    hedge=MarketSpec(market='hl::kPEPE', multiplier=Decimal(1000)),
    hedges={MarketSpec(market='aster:perp:1000PEPEUSDT', multiplier=Decimal(1000))},
    by_name={'btc': MarketSpec(market='hl::BTC')},
  )

  dumped = params.model_dump(mode='json')

  assert dumped['hedge'] == {'market': 'hl::kPEPE', 'multiplier': '1000'}
  assert SpecParams.model_validate_json(params.model_dump_json()) == params


def test_market_spec_marks_json_schema_format():
  schema = SpecParams.model_json_schema()
  ref = {'$ref': '#/$defs/MarketSpec'}
  props = schema['properties']

  assert schema['$defs']['MarketSpec']['format'] == 'market-spec'
  assert schema['$defs']['MarketSpec']['type'] == 'object'
  assert schema['$defs']['MarketSpec']['properties']['market'] == {
    'type': 'string',
    'format': 'market-id',
    'title': 'Market',
  }
  assert props['hedge'] == ref
  assert ref in props['fallback']['anyOf']
  assert props['hedges']['items'] == ref
  assert props['by_name']['additionalProperties'] == ref


class AccountParams(BaseParams):
  """Params with a required and an optional account."""

  account: AccountId
  fallback: AccountId | None = None


@pytest.mark.parametrize('account', ['hl', 'aster', 'hl-testnet'])
def test_account_id_accepts_bare_ids(account: str):
  assert AccountParams(account=account).account == account


@pytest.mark.parametrize('account', ['', 'hl:', 'hl:perp', ':perp'])
def test_account_id_rejects_qualified_or_empty_ids(account: str):
  with pytest.raises(pydantic.ValidationError, match='<account_id>'):
    AccountParams(account=account)


def test_account_id_marks_json_schema_format():
  props = AccountParams.model_json_schema()['properties']

  assert props['account'] == {
    'type': 'string',
    'format': 'account-id',
    'title': 'Account',
  }
  assert {'type': 'string', 'format': 'account-id'} in props['fallback']['anyOf']


class ExchangeParams(BaseParams):
  """Params with a required and an optional exchange."""

  exchange: ExchangeId
  fallback: ExchangeId | None = None


@pytest.mark.parametrize('exchange', ['hl:', 'dydx:perp', 'aster:spot'])
def test_exchange_id_accepts_qualified_ids(exchange: str):
  assert ExchangeParams(exchange=exchange).exchange == exchange


@pytest.mark.parametrize('exchange', ['hl', ':perp', ':', 'hl::BTC', 'hl:perp:BTC'])
def test_exchange_id_rejects_malformed_ids(exchange: str):
  with pytest.raises(pydantic.ValidationError, match='<account_id>:<exchange_id>'):
    ExchangeParams(exchange=exchange)


def test_exchange_id_marks_json_schema_format():
  props = ExchangeParams.model_json_schema()['properties']

  assert props['exchange'] == {
    'type': 'string',
    'format': 'exchange-id',
    'title': 'Exchange',
  }
  assert {'type': 'string', 'format': 'exchange-id'} in props['fallback']['anyOf']


def test_sdk_accounts_keep_configured_accounts_with_installed_connectors(
  monkeypatch: pytest.MonkeyPatch,
):
  monkeypatch.setattr(
    markets, 'connector_installed', lambda venue: venue.startswith('hyperliquid')
  )

  accounts = sdk_accounts(ACCOUNTS)

  assert sorted(accounts) == ['hl', 'hl_test']
  assert accounts['hl'] is ACCOUNTS['hl']


def test_connector_installed_finds_venue_packages():
  assert connector_installed('hyperliquid')
  assert connector_installed('hyperliquid_testnet')
  assert not connector_installed('not-a-venue')


def test_connector_module_of_hyphenated_venues():
  """Venue IDs with a hyphen live in an underscored package, testnets included."""
  assert connector_module('margin-trade') == 'tribulnation.margin_trade'
  assert connector_module('margin-trade-testnet') == 'tribulnation.margin_trade'
  assert connector_module('hyperliquid_testnet') == 'tribulnation.hyperliquid'
  assert mainnet_venue('margin-trade-testnet') == 'margin-trade'


def test_market_accounts_map_venues_to_catalogue_platforms():
  accounts = market_accounts(ACCOUNTS, catalogue())

  assert accounts == [
    {
      'id': 'dydx',
      'venue': 'dydx',
      'platform': 'dydx',
      'name': 'dYdX',
      'testnet': False,
    },
    {
      'id': 'hl',
      'venue': 'hyperliquid',
      'platform': 'hyperliquid',
      'name': 'Hyperliquid',
      'testnet': False,
      'icon': 'https://catalogue.tribulnation.com/icons/asset/hyperliquid.svg',
    },
    {
      'id': 'hl_test',
      'venue': 'hyperliquid_testnet',
      'platform': 'hyperliquid',
      'name': 'Hyperliquid',
      'testnet': True,
      'icon': 'https://catalogue.tribulnation.com/icons/asset/hyperliquid.svg',
    },
  ]


def test_market_listing_groups_active_markets_by_exchange():
  listing = market_listing('hyperliquid', catalogue())

  assert [(e['kind'], e['id']) for e in listing['exchanges']] == [
    ('perp', ''),
    ('spot', 'spot'),
    ('perp', 'xyz'),
  ]
  assert listing['exchanges'][0]['markets'] == [
    {
      'id': 'BTC',
      'base': 'bitcoin',
      'quote': 'usd-coin',
      'multiplier': Decimal(1),
      'url': 'https://app.hyperliquid.xyz/trade/BTC',
    },
    {'id': 'PURR', 'base': 'purr', 'quote': 'usd-coin', 'multiplier': Decimal(1)},
    {
      'id': 'kPURR',
      'base': 'purr',
      'quote': 'usd-coin',
      'multiplier': Decimal(1000),
    },
  ]
  assert listing['exchanges'][2]['markets'][0]['id'] == 'xyz:BTC'
  assert listing['assets'] == {
    'bitcoin': {
      'symbol': 'BTC',
      'name': 'Bitcoin',
      'icon': 'https://catalogue.tribulnation.com/icons/asset/bitcoin.svg',
    },
    'purr': {'symbol': 'PURR', 'name': 'Purr'},
    'usd-coin': {'symbol': 'USDC', 'name': 'USD Coin'},
  }


def margin_catalogue() -> Catalogue:
  """A Bitget-like catalogue with one spot, one spot-margin and one perpetual pair."""
  return Catalogue(
    assets={
      'bitcoin': {'id': 'bitcoin', 'display_name': 'Bitcoin', 'symbol': 'BTC'},
      'tether': {'id': 'tether', 'display_name': 'Tether', 'symbol': 'USDT'},
    },
    platforms={'bitget': {'kind': 'cex', 'display_name': 'Bitget'}},
    platforms_order=['bitget'],
    network_translations={},
    asset_translations={},
    spot_instruments={
      'bitget': {
        'BTCUSDT': {'exchange': 'spot', 'base': 'bitcoin', 'quote': 'tether'},
      }
    },
    margin_instruments={
      'bitget': {
        'BTCUSDT': {'exchange': 'margin', 'base': 'bitcoin', 'quote': 'tether'},
        'OLDUSDT': {
          'exchange': 'margin',
          'base': 'bitcoin',
          'quote': 'tether',
          'delisted': True,
        },
      }
    },
    perpetual_instruments={
      'bitget': {
        'BTCUSDT': {
          'exchange': 'perp',
          'base': 'bitcoin',
          'quote': 'tether',
          'settlement': 'tether',
        },
      }
    },
    debt_instruments={},
    pools={},
    spam={},
  )


def test_market_listing_lists_spot_margin_as_its_own_exchange():
  listing = market_listing('bitget', margin_catalogue())

  assert [(e['kind'], e['id']) for e in listing['exchanges']] == [
    ('spot', 'spot'),
    ('margin', 'margin'),
    ('perp', 'perp'),
  ]
  assert listing['exchanges'][1]['markets'] == [
    {'id': 'BTCUSDT', 'base': 'bitcoin', 'quote': 'tether', 'multiplier': Decimal(1)}
  ]


def test_market_accounts_list_a_platform_with_only_margin_markets():
  only_margin = margin_catalogue()
  only_margin.spot_instruments.clear()
  only_margin.perpetual_instruments.clear()
  accounts = EngineConfig.model_validate(
    {'accounts': {'bitget': {'venue': 'bitget'}}}
  ).accounts

  assert [a['id'] for a in market_accounts(accounts, only_margin)] == ['bitget']
  assert [e['kind'] for e in market_listing('bitget', only_margin)['exchanges']] == [
    'margin'
  ]


@pytest.mark.asyncio
async def test_market_catalogue_loads_once_then_refreshes(
  monkeypatch: pytest.MonkeyPatch,
):
  calls: list[str] = []
  loaded = catalogue()

  def load(**kwargs: Any) -> Catalogue:
    calls.append('load')
    return loaded

  monkeypatch.setattr(Catalogue, 'load', staticmethod(load))
  listings = MarketCatalogue(ACCOUNTS)

  assert [a['id'] for a in await listings.list_accounts()] == ['dydx', 'hl', 'hl_test']
  assert await listings.load() is loaded
  assert calls == ['load']


class UnreachableCatalogue(MarketCatalogue):
  """A catalogue whose first download fails."""

  async def load(self) -> Catalogue:
    """Fail as an unreachable site with no cached copy does."""
    raise OSError('no route to host')


@pytest_asyncio.fixture
async def manager(tmp_path) -> AsyncIterator[Manager]:
  """A manager on a runtime whose SDK is never called by the market endpoints."""
  runtime = Runtime(cast(Any, object()))
  async with Manager(runtime, Store(tmp_path / 'engine.db')) as manager:
    yield manager


async def get(manager: Manager, listings: MarketCatalogue, path: str):
  """GET a path of the manager API serving `listings`."""
  transport = ASGITransport(app=manager_api(manager, markets=listings))
  async with AsyncClient(transport=transport, base_url='http://test') as client:
    return await client.get(path)


@pytest.mark.asyncio
async def test_market_api_serves_accounts_and_listings(manager: Manager):
  listings = MarketCatalogue(ACCOUNTS, catalogue=catalogue())
  accounts = await get(manager, listings, '/api/markets')
  listing = await get(manager, listings, '/api/markets/dydx')
  hl = await get(manager, listings, '/api/markets/hl')
  missing = await get(manager, listings, '/api/markets/nope')

  assert [a['id'] for a in accounts.json()] == ['dydx', 'hl', 'hl_test']
  assert listing.json()['exchanges'] == [
    {
      'id': 'perp',
      'kind': 'perp',
      'markets': [
        {'id': 'BTC-USD', 'base': 'bitcoin', 'quote': 'usd-coin', 'multiplier': '1'}
      ],
    },
  ]
  assert hl.json()['exchanges'][0]['markets'][2] == {
    'id': 'kPURR',
    'base': 'purr',
    'quote': 'usd-coin',
    'multiplier': '1000',
  }
  assert missing.status_code == 404


@pytest.mark.asyncio
async def test_market_api_reports_an_unreachable_catalogue(manager: Manager):
  listings = UnreachableCatalogue(ACCOUNTS)

  accounts = await get(manager, listings, '/api/markets')
  listing = await get(manager, listings, '/api/markets/hl')

  assert accounts.status_code == listing.status_code == 503
  assert 'no route to host' in accounts.json()['detail']
