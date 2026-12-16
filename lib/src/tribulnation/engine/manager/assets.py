"""Asset picker: the `AssetId` params marker, and catalogue asset search."""

from collections.abc import Mapping
import re

import pydantic
from typing_extensions import TYPE_CHECKING, Annotated, NotRequired, TypedDict

from .markets import icon_url, mainnet_venue, platform_instruments

if TYPE_CHECKING:
  from tribulnation.catalogue import Asset, Catalogue
  from tribulnation.sdk import Account

ASSET_ID_FORMAT = 'asset-id'
"""JSON-schema `format` of `AssetId` fields; the dashboard shows an asset picker for them."""

ASSET_ID = re.compile(r'^[a-z0-9][a-z0-9_-]{0,47}$')
"""Asset IDs: lowercase letters, digits, `-` and `_`, starting with a letter or digit, at
most 48 characters. Catalogue IDs (`bitcoin`, `usd-coin`) are lowercase kebab-case, so they
all match; so do uncatalogued ones such as the sim's `btc`."""

SEARCH_LIMIT = 100
"""The most assets one search returns"""


def validate_asset_id(value: str) -> str:
  """Check that a value is shaped like a catalogue asset ID (`ASSET_ID`).

  Raises:
    ValueError: if it has other characters, upper case, or more than 48 of them.
  """
  if not ASSET_ID.match(value):
    raise ValueError(
      f'Expected a catalogue asset ID such as "bitcoin" (lowercase letters, digits, '
      f'"-" and "_"), got {value!r}.'
    )
  return value


AssetId = Annotated[
  str,
  pydantic.AfterValidator(validate_asset_id),
  pydantic.WithJsonSchema({'type': 'string', 'format': ASSET_ID_FORMAT}),
]
"""A catalogue asset ID, such as `bitcoin`, as a params field.

The ID is checked for its shape only, so an asset the catalogue doesn't know (the sim's
`btc`) is accepted.

Examples:
  ```python
  class GroupParams(BaseParams):
    asset: AssetId = 'bitcoin'
  ```
"""


class AssetEntry(TypedDict):
  """A catalogue asset, as the asset picker lists it."""

  id: str
  """Catalogue asset ID, e.g. `bitcoin`"""
  symbol: str
  name: str
  icon: NotRequired[str]
  """Absolute icon URL"""
  accounts: list[str]
  """Accounts with an active market whose base is the asset, by ID"""


def listed_bases(
  accounts: Mapping[str, 'Account'], catalogue: 'Catalogue'
) -> dict[str, list[str]]:
  """The accounts with an active market of each base asset, by asset ID.

  Args:
    accounts: Accounts market IDs can use, by ID.
    catalogue: Catalogue whose instruments are read.
  """
  by_platform: dict[str, set[str]] = {}
  for account in accounts.values():
    platform = mainnet_venue(account.venue)
    if platform not in by_platform:
      by_platform[platform] = {
        instrument['base']
        for _, _, instrument in platform_instruments(platform, catalogue)
        if instrument.get('exchange') is not None and not instrument.get('delisted')
      }
  out: dict[str, list[str]] = {}
  for account_id, account in sorted(accounts.items()):
    for base in by_platform[mainnet_venue(account.venue)]:
      out.setdefault(base, []).append(account_id)
  return out


def asset_entry(asset: 'Asset', accounts: list[str]) -> AssetEntry:
  """Describe a catalogue asset for the picker."""
  out = AssetEntry(
    id=asset['id'],
    symbol=asset['symbol'],
    name=asset['display_name'],
    accounts=accounts,
  )
  if 'icon' in asset:
    out['icon'] = icon_url(asset['icon'])
  return out


def match_rank(query: str, *, asset_id: str, symbol: str, name: str) -> int | None:
  """How well an asset matches a lowercase query: 0 for its ID or symbol exactly, 1 for a
  prefix of its ID, symbol or name, 2 for a part of them; `None` for no match."""
  terms = (asset_id.lower(), symbol.lower(), name.lower())
  if query in terms[:2]:
    return 0
  elif any(term.startswith(query) for term in terms):
    return 1
  elif any(query in term for term in terms):
    return 2


def search_assets(
  catalogue: 'Catalogue',
  listed: Mapping[str, list[str]],
  *,
  query: str = '',
  limit: int = 20,
) -> list[AssetEntry]:
  """Search catalogue assets by ID, symbol or name.

  Best matches come first, and among equal ones the assets the accounts trade; merged
  assets (`replaced_by`) are left out. Without a query, only the assets the accounts trade
  are listed, those most of them trade first.

  Args:
    catalogue: Catalogue whose assets are searched.
    listed: The accounts trading each asset, by asset ID (see `listed_bases`); they
      rank the assets.
    query: Text to look for, case aside.
    limit: The most assets to return, at most `SEARCH_LIMIT`.
  """
  needle = query.strip().lower()
  ranked: list[tuple[tuple[int, int, str, str], 'Asset']] = []
  for asset_id, asset in catalogue.assets.items():
    held = len(listed.get(asset_id, []))
    if needle:
      rank = match_rank(
        needle, asset_id=asset_id, symbol=asset['symbol'], name=asset['display_name']
      )
    else:
      rank = 0 if held else None
    if rank is not None and 'replaced_by' not in asset:
      name = asset['display_name'].lower()
      ranked.append(((rank, -held, name, asset_id), asset))
  ranked.sort(key=lambda item: item[0])
  return [
    asset_entry(asset, listed.get(asset['id'], []))
    for _, asset in ranked[: max(0, min(limit, SEARCH_LIMIT))]
  ]


def find_asset(
  catalogue: 'Catalogue', listed: Mapping[str, list[str]], asset_id: str
) -> AssetEntry | None:
  """One catalogue asset by ID, with the accounts that trade it (from `listed`, see
  `listed_bases`); `None` if it isn't catalogued."""
  if (asset := catalogue.assets.get(asset_id)) is not None:
    return asset_entry(asset, list(listed.get(asset_id, [])))
