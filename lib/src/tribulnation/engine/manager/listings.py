"""`MarketCatalogue`: the market and asset pickers' listings of a set of accounts, served
from the market catalogue."""

from collections.abc import Mapping
from dataclasses import dataclass, field
import asyncio

from typing_extensions import TYPE_CHECKING

from .assets import AssetEntry, find_asset, listed_bases, search_assets
from .markets import (
  MarketAccount,
  MarketListing,
  mainnet_venue,
  market_accounts,
  market_listing,
)

if TYPE_CHECKING:
  from tribulnation.catalogue import Catalogue
  from tribulnation.sdk import Account


@dataclass(eq=False)
class MarketCatalogue:
  """Serve market listings and asset search for a set of accounts.

  The catalogue is loaded on first use and then refreshed at most daily (see
  `Catalogue.maybe_refresh`), always in a worker thread.
  """

  accounts: Mapping[str, 'Account']
  """Accounts market IDs can use, by ID (see `sdk_accounts`)"""
  catalogue: 'Catalogue | None' = None
  """Loaded catalogue; `None` until first use"""
  lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

  async def load(self) -> 'Catalogue':
    """Return the current catalogue, loading or refreshing it as needed.

    Raises:
      OSError: The catalogue site is unreachable and there is no cached copy.
    """
    from tribulnation.catalogue import Catalogue

    async with self.lock:
      if self.catalogue is None:
        self.catalogue = await asyncio.to_thread(Catalogue.load, silent=True)
      else:
        self.catalogue = await asyncio.to_thread(self.catalogue.maybe_refresh)
      return self.catalogue

  def has_account(self, account_id: str) -> bool:
    """Whether `listing` knows an account of that ID."""
    return account_id in self.accounts

  async def list_accounts(self) -> list[MarketAccount]:
    """Accounts whose markets the catalogue lists."""
    return market_accounts(self.accounts, await self.load())

  async def listing(self, account_id: str) -> MarketListing:
    """Markets of one account.

    Raises:
      KeyError: If no account has that ID.
      OSError: The catalogue site is unreachable and there is no cached copy.
    """
    account = self.accounts[account_id]
    return market_listing(mainnet_venue(account.venue), await self.load())

  def listed_bases(self, catalogue: 'Catalogue') -> dict[str, list[str]]:
    """The accounts trading each base asset, by asset ID, that asset search ranks by."""
    return listed_bases(self.accounts, catalogue)

  async def search_assets(
    self, *, query: str = '', limit: int = 20
  ) -> list[AssetEntry]:
    """Assets matching a search, best first (see `assets.search_assets`).

    Raises:
      OSError: The catalogue site is unreachable and there is no cached copy.
    """
    catalogue = await self.load()
    listed = self.listed_bases(catalogue)
    return search_assets(catalogue, listed, query=query, limit=limit)

  async def find_asset(self, asset_id: str) -> AssetEntry | None:
    """One asset by ID, with the accounts that trade it; `None` if it isn't catalogued.

    Raises:
      OSError: The catalogue site is unreachable and there is no cached copy.
    """
    catalogue = await self.load()
    return find_asset(catalogue, self.listed_bases(catalogue), asset_id)
