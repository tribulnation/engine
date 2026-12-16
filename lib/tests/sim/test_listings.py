"""`SimCatalogue`: the sim accounts and their markets in the market picker, with and without the catalogue."""

from decimal import Decimal

import pytest

from tribulnation.catalogue import Catalogue
from tribulnation.engine.config import EngineConfig
from tribulnation.engine.sim.config import SimConfig
from tribulnation.engine.sim.listings import SimCatalogue, symbol_index

SIM = SimConfig.model_validate(
  {
    'assets': {
      'btc': {'price': '60000'},
      'ETH': {'price': '3000'},
      'zzz': {'price': '1'},
    },
    'accounts': {
      'sim': {
        'markets': {
          'BTC': {'asset': 'btc'},
          'ETH': {'asset': 'ETH'},
          'ZZZ': {'asset': 'zzz'},
        },
      },
      'b': {'quote': 'USDT', 'markets': {'BTC': {'asset': 'btc'}}},
      'empty': {},
    },
  }
)
ACCOUNTS = EngineConfig.model_validate(
  {'accounts': {'hl': {'venue': 'hyperliquid'}, 'b': {'venue': 'hyperliquid'}}}
).accounts


def perp(base: str) -> dict:
  """A Hyperliquid perpetual of `base`, quoted in USDC."""
  return {'exchange': '', 'base': base, 'quote': 'usd-coin', 'settlement': 'usd-coin'}


def catalogue() -> Catalogue:
  """A tiny catalogue where two assets share the symbol ETH, one of them traded."""
  return Catalogue(
    assets={
      'bitcoin': {
        'id': 'bitcoin',
        'display_name': 'Bitcoin',
        'symbol': 'BTC',
        'icon': 'icons/asset/bitcoin.svg',
      },
      'old-bitcoin': {
        'id': 'old-bitcoin',
        'display_name': 'Old Bitcoin',
        'symbol': 'BTC',
        'replaced_by': 'bitcoin',
      },
      'binance-peg-ethereum': {
        'id': 'binance-peg-ethereum',
        'display_name': 'Binance-Peg Ethereum',
        'symbol': 'ETH',
      },
      'ethereum': {'id': 'ethereum', 'display_name': 'Ethereum', 'symbol': 'ETH'},
      'usd-coin': {'id': 'usd-coin', 'display_name': 'USD Coin', 'symbol': 'USDC'},
      'purr': {'id': 'purr', 'display_name': 'Purr', 'symbol': 'PURR'},
    },
    platforms={
      'hyperliquid': {
        'kind': 'dex',
        'display_name': 'Hyperliquid',
        'icon': 'icons/asset/hyperliquid.svg',
      },
    },
    platforms_order=['hyperliquid'],
    network_translations={},
    asset_translations={},
    spot_instruments={},
    perpetual_instruments={
      'hyperliquid': {'ETH': perp('ethereum'), 'PURR': perp('purr')},
    },
    debt_instruments={},
    pools={},
    spam={},
  )


class OfflineCatalogue(SimCatalogue):
  """A sim catalogue whose catalogue site is unreachable, with no cached copy."""

  async def load(self) -> Catalogue:
    """Fail as an unreachable site with no cached copy does."""
    raise OSError('no route to host')


def test_symbols_skip_merged_assets_and_prefer_the_traded_one():
  symbols = symbol_index(catalogue())

  assert symbols['BTC'] == 'bitcoin'
  assert symbols['ETH'] == 'ethereum'


@pytest.mark.asyncio
async def test_sim_accounts_come_first_and_hide_a_configured_one_of_their_id():
  listings = SimCatalogue(ACCOUNTS, catalogue=catalogue(), sim=SIM)

  accounts = await listings.list_accounts()

  assert [(a['id'], a['name'], a['testnet']) for a in accounts] == [
    ('b', 'Simulator', False),
    ('sim', 'Simulator', False),
    ('hl', 'Hyperliquid', False),
  ]
  assert accounts[0] == {
    'id': 'b',
    'venue': 'hyperliquid_testnet',
    'platform': 'sim',
    'name': 'Simulator',
    'testnet': False,
  }


@pytest.mark.asyncio
async def test_sim_markets_keep_config_names_and_take_the_catalogue_ones():
  listings = SimCatalogue(ACCOUNTS, catalogue=catalogue(), sim=SIM)

  listing = await listings.listing('sim')

  assert listing['exchanges'] == [
    {
      'id': 'perp',
      'kind': 'perp',
      'markets': [
        {'id': 'BTC', 'base': 'btc', 'quote': 'USDC', 'multiplier': Decimal(1)},
        {'id': 'ETH', 'base': 'ETH', 'quote': 'USDC', 'multiplier': Decimal(1)},
        {'id': 'ZZZ', 'base': 'zzz', 'quote': 'USDC', 'multiplier': Decimal(1)},
      ],
    }
  ]
  assert listing['assets'] == {
    'btc': {
      'symbol': 'BTC',
      'name': 'Bitcoin',
      'icon': 'https://catalogue.tribulnation.com/icons/asset/bitcoin.svg',
    },
    'ETH': {'symbol': 'ETH', 'name': 'Ethereum'},
    'USDC': {'symbol': 'USDC', 'name': 'USD Coin'},
    'zzz': {'symbol': 'ZZZ', 'name': 'ZZZ'},
  }
  quoted = await listings.listing('b')
  assert quoted['exchanges'][0]['markets'][0]['quote'] == 'USDT'
  assert quoted['assets']['USDT'] == {'symbol': 'USDT', 'name': 'USDT'}
  assert (await listings.listing('empty'))['exchanges'] == []
  assert (await listings.listing('hl'))['exchanges'][0]['markets'][0]['id'] == 'ETH'
  assert listings.has_account('sim') and listings.has_account('hl')
  assert not listings.has_account('nope')
  with pytest.raises(KeyError):
    await listings.listing('nope')


def test_the_symbol_index_is_built_once_per_catalogue():
  listings = SimCatalogue(ACCOUNTS, sim=SIM)
  first, second = catalogue(), catalogue()

  index = listings.symbols(first)

  assert listings.symbols(first) is index
  assert listings.symbols(second) is not index
  assert listings.symbols(None) == {}


@pytest.mark.asyncio
async def test_sim_markets_list_without_the_catalogue():
  listings = OfflineCatalogue(ACCOUNTS, sim=SIM)

  accounts = await listings.list_accounts()
  listing = await listings.listing('sim')

  assert [a['id'] for a in accounts] == ['b', 'sim']
  assert [m['base'] for m in listing['exchanges'][0]['markets']] == [
    'btc',
    'ETH',
    'zzz',
  ]
  assert listing['assets']['btc'] == {'symbol': 'BTC', 'name': 'BTC'}
  assert listing['assets']['USDC'] == {'symbol': 'USDC', 'name': 'USDC'}
  with pytest.raises(OSError):
    await listings.listing('hl')


@pytest.mark.asyncio
async def test_asset_search_lists_the_sim_assets_by_name_first():
  listings = SimCatalogue(ACCOUNTS, catalogue=catalogue(), sim=SIM)

  listed = listings.listed_bases(catalogue())
  traded = await listings.search_assets()
  bit = await listings.search_assets(query='bit')

  assert listed['btc'] == ['b', 'sim']
  assert listed['ETH'] == ['sim']
  assert listed['ethereum'] == ['hl']
  assert [(a['id'], a['name'], a['accounts']) for a in traded] == [
    ('btc', 'Bitcoin', ['b', 'sim']),
    ('zzz', 'ZZZ', ['sim']),
    ('ethereum', 'Ethereum', ['hl']),
    ('purr', 'Purr', ['hl']),
  ]
  assert [a['id'] for a in bit] == ['btc', 'bitcoin']
  assert len(await listings.search_assets(limit=1)) == 1


@pytest.mark.asyncio
async def test_find_asset_resolves_a_sim_name():
  listings = SimCatalogue(ACCOUNTS, catalogue=catalogue(), sim=SIM)

  assert await listings.find_asset('btc') == {
    'id': 'btc',
    'symbol': 'BTC',
    'name': 'Bitcoin',
    'icon': 'https://catalogue.tribulnation.com/icons/asset/bitcoin.svg',
    'accounts': ['b', 'sim'],
  }
  bitcoin = await listings.find_asset('bitcoin')
  assert bitcoin is not None and bitcoin['accounts'] == []
  assert await listings.find_asset('nope') is None


@pytest.mark.asyncio
async def test_sim_assets_are_found_without_the_catalogue():
  listings = OfflineCatalogue(ACCOUNTS, sim=SIM)

  found = await listings.search_assets(query='b')

  assert [(a['id'], a['name'], a['accounts']) for a in found] == [
    ('btc', 'BTC', ['b', 'sim'])
  ]
  assert (await listings.find_asset('zzz')) == {
    'id': 'zzz',
    'symbol': 'ZZZ',
    'name': 'ZZZ',
    'accounts': ['sim'],
  }
  with pytest.raises(OSError):
    await listings.find_asset('bitcoin')
