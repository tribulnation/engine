"""Market picker: the `AccountId`, `ExchangeId`, `MarketId` and `MarketSpec` params
markers, and catalogue-backed market listings."""

from collections.abc import Iterable, Mapping
from decimal import Decimal
import importlib.util

import pydantic
from typing_extensions import TYPE_CHECKING, Annotated, NotRequired, TypedDict

from tribulnation.sdk.market import MarketKind, QualifiedExchangeId, QualifiedMarketId

if TYPE_CHECKING:
  from tribulnation.catalogue import Catalogue, Margin, Perpetual, Spot
  from tribulnation.sdk import Account

ACCOUNT_ID_FORMAT = 'account-id'
"""JSON-schema `format` of `AccountId` fields; the dashboard shows an account picker for them."""
EXCHANGE_ID_FORMAT = 'exchange-id'
"""JSON-schema `format` of `ExchangeId` fields; the dashboard shows an exchange picker for them."""
MARKET_ID_FORMAT = 'market-id'
"""JSON-schema `format` of `MarketId` fields; the dashboard shows a market picker for them."""
MARKET_SPEC_FORMAT = 'market-spec'
"""JSON-schema `format` of the `MarketSpec` object schema; the dashboard shows a market
picker and a multiplier input for it."""

CATALOGUE_URL = 'https://catalogue.tribulnation.com/'
"""Site that catalogue icon paths are relative to."""


def validate_account_id(value: str) -> str:
  """Check that a value is a bare `<account_id>`: one non-empty segment without colons.

  Raises:
    ValueError: if the value is empty or contains a colon.
  """
  if not value or ':' in value:
    raise ValueError(f'Expected "<account_id>" without colons, got {value!r}.')
  return value


def validate_exchange_id(value: str) -> str:
  """Check that a value is a qualified `<account_id>:<exchange_id>`.

  The exchange ID may be empty (a venue's default exchange, e.g. `hl:`), but may not
  contain further colons. Parsing is the SDK's `QualifiedExchangeId.parse`.

  Raises:
    ValueError: if the account segment is missing, or there are not exactly two segments.
  """
  QualifiedExchangeId.parse(value)
  return value


def validate_market_id(value: str) -> str:
  """Check that a value is a qualified `<account_id>:<exchange_id>:<market_id>`.

  The exchange ID may be empty (a venue's default exchange, e.g. `hl::BTC`), and the
  market ID may itself contain colons (e.g. `hl:spot:PURR/USDC:0`). Parsing is the
  SDK's `QualifiedMarketId.parse`.

  Raises:
    ValueError: if the account or market segment is missing.
  """
  QualifiedMarketId.parse(value)
  return value


MarketId = Annotated[
  str,
  pydantic.AfterValidator(validate_market_id),
  pydantic.WithJsonSchema({'type': 'string', 'format': MARKET_ID_FORMAT}),
]
"""A qualified SDK market ID, `<account_id>:<exchange_id>:<market_id>`, as a params field.

Examples:
  ```python
  class MakerParams(BaseParams):
    maker: MarketId
    hedger: MarketId = 'hl::BTC'
  ```
"""

AccountId = Annotated[
  str,
  pydantic.AfterValidator(validate_account_id),
  pydantic.WithJsonSchema({'type': 'string', 'format': ACCOUNT_ID_FORMAT}),
]
"""An SDK account ID, `<account_id>` (the first segment of a market ID), as a params field.

Examples:
  ```python
  class SweeperParams(BaseParams):
    account: AccountId = 'hl'
  ```
"""

ExchangeId = Annotated[
  str,
  pydantic.AfterValidator(validate_exchange_id),
  pydantic.WithJsonSchema({'type': 'string', 'format': EXCHANGE_ID_FORMAT}),
]
"""A qualified SDK exchange ID, `<account_id>:<exchange_id>`, as a params field.

The exchange ID may be empty for a venue's default exchange (e.g. `hl:`).

Examples:
  ```python
  class FundingParams(BaseParams):
    exchange: ExchangeId = 'dydx:perp'
    fallback: ExchangeId = 'hl:'
  ```
"""


class MarketSpec(
  pydantic.BaseModel,
  frozen=True,
  json_schema_extra={'format': MARKET_SPEC_FORMAT},
):
  """A market and its contract multiplier, as a params field.

  A plain market ID validates as a spec with multiplier 1, so `'hl::BTC'` works
  wherever a `MarketSpec` is expected (e.g. in `engine.toml`). Specs are hashable, so
  they fit in `set[MarketSpec]` params.

  Examples:
    ```python
    class HedgerParams(BaseParams):
      hedges: set[MarketSpec]


    HedgerParams.model_validate(
      {'hedges': ['hl::BTC', {'market': 'hl::kPEPE', 'multiplier': 1000}]}
    )
    ```
  """

  market: MarketId
  multiplier: Decimal = pydantic.Field(default=Decimal(1), gt=0)
  """Asset units per unit of the market's quantity (e.g. 1000 for Hyperliquid kPEPE)"""

  @pydantic.model_validator(mode='before')
  @classmethod
  def from_market_id(cls, data: object) -> object:
    """Accept a plain market ID as a spec with the default multiplier."""
    if isinstance(data, str):
      return {'market': data}
    return data

  @property
  def account(self) -> AccountId:
    """Account of the market, its first segment (`'hl'` for `'hl::BTC'`)."""
    return QualifiedMarketId.parse(self.market).account_id

  @property
  def exchange(self) -> ExchangeId:
    """Qualified exchange of the market, `<account_id>:<exchange_id>` (`'hl:'` for
    `'hl::BTC'`)."""
    return QualifiedMarketId.parse(self.market).exchange.id


class MarketAccount(TypedDict):
  """An account the picker builds market IDs for."""

  id: str
  """Account ID: the first segment of a market ID"""
  venue: str
  """SDK venue of the account"""
  platform: str
  """Catalogue platform its markets are listed from"""
  name: str
  """Platform display name"""
  testnet: bool
  """Whether the account trades on a testnet, whose markets are listed from mainnet"""
  icon: NotRequired[str]
  """Absolute icon URL"""


class MarketAsset(TypedDict):
  """A base or quote asset of the listed markets."""

  symbol: str
  name: str
  icon: NotRequired[str]
  """Absolute icon URL"""


class MarketEntry(TypedDict):
  """A market within an exchange."""

  id: str
  """SDK market ID within its exchange: the last segment of a market ID"""
  base: str
  """Base asset ID, a key of `MarketListing.assets`"""
  quote: str
  """Quote asset ID, a key of `MarketListing.assets`"""
  multiplier: Decimal
  """Base asset units per unit of the market's quantity (e.g. 1000 for Hyperliquid
  kPEPE); 1 unless the catalogue says otherwise"""
  url: NotRequired[str]
  """Trading page on the venue"""


class MarketExchange(TypedDict):
  """An SDK exchange of a venue, with its active markets."""

  id: str
  """SDK exchange ID: the middle segment of a market ID, empty for a venue's default"""
  kind: MarketKind
  markets: list[MarketEntry]


class MarketListing(TypedDict):
  """Everything the picker needs to choose a market of one account."""

  exchanges: list[MarketExchange]
  """Exchanges by descending market count"""
  assets: dict[str, MarketAsset]
  """Assets referenced by the markets, by catalogue asset ID"""


def mainnet_venue(venue: str) -> str:
  """Mainnet of an SDK venue (`hyperliquid_testnet` -> `hyperliquid`,
  `margin-trade-testnet` -> `margin-trade`).

  It is also the venue's catalogue platform; its connector package is
  `connector_module`.
  """
  return venue.removesuffix('_testnet').removesuffix('-testnet')


def connector_module(venue: str) -> str:
  """Module of a venue's SDK connector: `margin-trade` is `tribulnation.margin_trade`."""
  return f'tribulnation.{mainnet_venue(venue).replace("-", "_")}'


def connector_installed(venue: str) -> bool:
  """Whether the SDK connector of a venue is installed (e.g. `tribulnation.aster`)."""
  return importlib.util.find_spec(connector_module(venue)) is not None


def sdk_accounts(configured: Mapping[str, 'Account']) -> dict[str, 'Account']:
  """Accounts the gateway resolves market IDs with, if their connector is installed.

  The SDK has no implicit accounts, so these are only the `configured` ones.

  Args:
    configured: Accounts from `engine.toml`, by ID.
  """
  return {
    account_id: account
    for account_id, account in configured.items()
    if connector_installed(account.venue)
  }


def icon_url(path: str) -> str:
  """Absolute URL of a catalogue icon path."""
  return CATALOGUE_URL + path


def platform_instruments(
  platform: str, catalogue: 'Catalogue'
) -> Iterable[tuple[MarketKind, str, 'Spot | Margin | Perpetual']]:
  """Yield `(kind, market_id, instrument)` for every spot, spot-margin and perpetual
  of a platform."""
  for market_id, spot in catalogue.spot_instruments.get(platform, {}).items():
    yield 'spot', market_id, spot
  for market_id, margin in catalogue.margin_instruments.get(platform, {}).items():
    yield 'margin', market_id, margin
  for market_id, perp in catalogue.perpetual_instruments.get(platform, {}).items():
    yield 'perp', market_id, perp


def market_accounts(
  accounts: Mapping[str, 'Account'], catalogue: 'Catalogue'
) -> list[MarketAccount]:
  """Describe the accounts whose platform lists markets in the catalogue, by name."""
  out: list[MarketAccount] = []
  for account_id, account in accounts.items():
    platform = mainnet_venue(account.venue)
    info = catalogue.platforms.get(platform)
    listed = (
      platform in catalogue.spot_instruments
      or platform in catalogue.margin_instruments
      or platform in catalogue.perpetual_instruments
    )
    if info is None or not listed:
      continue
    item = MarketAccount(
      id=account_id,
      venue=account.venue,
      platform=platform,
      name=info['display_name'],
      testnet=platform != account.venue,
    )
    if 'icon' in info:
      item['icon'] = icon_url(info['icon'])
    out.append(item)
  return sorted(out, key=lambda item: (item['name'].lower(), item['id']))


def market_asset(asset_id: str, catalogue: 'Catalogue') -> MarketAsset:
  """Describe a catalogue asset, falling back to its ID when it is not catalogued."""
  asset = catalogue.assets.get(asset_id)
  if asset is None:
    return MarketAsset(symbol=asset_id, name=asset_id)
  out = MarketAsset(symbol=asset['symbol'], name=asset['display_name'])
  if 'icon' in asset:
    out['icon'] = icon_url(asset['icon'])
  return out


def market_listing(platform: str, catalogue: 'Catalogue') -> MarketListing:
  """List a platform's active markets grouped by SDK exchange.

  Delisted markets and instruments without an SDK exchange ID are left out. Markets
  keep the catalogue order.
  """
  groups: dict[tuple[MarketKind, str], list[MarketEntry]] = {}
  asset_ids: set[str] = set()
  for kind, market_id, instrument in platform_instruments(platform, catalogue):
    exchange_id = instrument.get('exchange')
    if exchange_id is None or instrument.get('delisted'):
      continue
    entry = MarketEntry(
      id=market_id,
      base=instrument['base'],
      quote=instrument['quote'],
      multiplier=Decimal(instrument.get('multiplier', 1)),
    )
    if 'url' in instrument:
      entry['url'] = instrument['url']
    groups.setdefault((kind, exchange_id), []).append(entry)
    asset_ids.update((instrument['base'], instrument['quote']))

  exchanges = [
    MarketExchange(id=exchange_id, kind=kind, markets=markets)
    for (kind, exchange_id), markets in groups.items()
  ]
  exchanges.sort(key=lambda exchange: -len(exchange['markets']))
  return MarketListing(
    exchanges=exchanges,
    assets={
      asset_id: market_asset(asset_id, catalogue) for asset_id in sorted(asset_ids)
    },
  )
