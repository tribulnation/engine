"""The market and asset pickers under `tn engine sim`: the simulated accounts, their markets
and assets, next to the catalogue listings of `engine.toml`'s accounts."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from typing_extensions import TYPE_CHECKING

from tribulnation.engine.manager.assets import (
  ASSET_ID,
  SEARCH_LIMIT,
  AssetEntry,
  match_rank,
)
from tribulnation.engine.manager.listings import MarketCatalogue
from tribulnation.engine.manager.markets import (
  MarketAccount,
  MarketAsset,
  MarketEntry,
  MarketExchange,
  MarketListing,
  market_accounts,
  market_asset,
  platform_instruments,
)

from .config import AccountConfig, SimConfig

if TYPE_CHECKING:
  from tribulnation.catalogue import Catalogue

SIM_NAME = 'Simulator'
"""Display name of every sim account"""
SIM_PLATFORM = 'sim'
"""Platform of the sim accounts: not a catalogue one"""
SIM_EXCHANGE = 'perp'
"""The one exchange of a sim account: its markets are `<account>:perp:<symbol>`"""


def symbol_index(catalogue: 'Catalogue') -> dict[str, str]:
  """Catalogue asset ID by upper-case symbol, of the assets not merged into another.

  Where assets share a symbol (`ETH`: `ethereum` and `binance-peg-ethereum`), the one
  most markets have as base wins, then the first ID.
  """
  markets: dict[str, int] = {}
  for platform in {
    *catalogue.spot_instruments,
    *catalogue.margin_instruments,
    *catalogue.perpetual_instruments,
  }:
    for _, _, instrument in platform_instruments(platform, catalogue):
      markets[instrument['base']] = markets.get(instrument['base'], 0) + 1
  best: dict[str, tuple[int, str]] = {}
  for asset_id, asset in catalogue.assets.items():
    if 'replaced_by' in asset:
      continue
    symbol = asset['symbol'].upper()
    rank = (-markets.get(asset_id, 0), asset_id)
    if symbol not in best or rank < best[symbol]:
      best[symbol] = rank
  return {symbol: asset_id for symbol, (_, asset_id) in best.items()}


def sim_asset(
  name: str, catalogue: 'Catalogue | None', symbols: Mapping[str, str]
) -> MarketAsset:
  """Describe a sim asset or quote (`btc`, `USDC`) by its catalogue counterpart.

  That is the catalogue asset whose ID is the name, or else whose symbol is the name in
  upper case (`btc` is Bitcoin). Without one, or without a catalogue, the symbol and
  name are the name in upper case.

  Args:
    name: Asset name in `[sim.assets]`, or an account's `quote`.
    catalogue: Catalogue to look the asset up in; `None` when it couldn't be loaded.
    symbols: `symbol_index` of the catalogue.
  """
  asset_id = None
  if catalogue is not None:
    asset = catalogue.assets.get(name)
    asset_id = (
      name if asset and 'replaced_by' not in asset else symbols.get(name.upper())
    )
  if catalogue is not None and asset_id is not None:
    return market_asset(asset_id, catalogue)
  else:
    return MarketAsset(symbol=name.upper(), name=name.upper())


def sim_listing(
  account: AccountConfig, catalogue: 'Catalogue | None', symbols: Mapping[str, str]
) -> MarketListing:
  """List a sim account's markets: one `perp` exchange, quoted in the account's quote,
  in config order.

  Bases and quotes keep their config names (`btc`, the asset a sim process names), and
  take their symbol, name and icon from the catalogue (see `sim_asset`).

  Args:
    account: The account's `[sim.accounts.<account>]` table.
    catalogue: Catalogue that names the assets; `None` when it couldn't be loaded.
    symbols: `symbol_index` of the catalogue.
  """
  markets = [
    MarketEntry(
      id=symbol, base=market.asset, quote=account.quote, multiplier=Decimal(1)
    )
    for symbol, market in account.markets.items()
  ]
  names = {account.quote, *(market.asset for market in account.markets.values())}
  exchange = MarketExchange(id=SIM_EXCHANGE, kind='perp', markets=markets)
  return MarketListing(
    exchanges=[exchange] if markets else [],
    assets={name: sim_asset(name, catalogue, symbols) for name in sorted(names)},
  )


def sim_accounts(sim: SimConfig) -> list[MarketAccount]:
  """Describe the sim accounts with markets, by ID."""
  return [
    MarketAccount(
      id=account_id,
      venue=account.venue_id,
      platform=SIM_PLATFORM,
      name=SIM_NAME,
      testnet=False,
    )
    for account_id, account in sorted(sim.accounts.items())
    if account.markets
  ]


def sim_listed(sim: SimConfig) -> dict[str, list[str]]:
  """The sim accounts trading each `[sim.assets]` asset, by its name."""
  out: dict[str, list[str]] = {}
  for account_id, account in sorted(sim.accounts.items()):
    for market in account.markets.values():
      if account_id not in (traded := out.setdefault(market.asset, [])):
        traded.append(account_id)
  return out


@dataclass(eq=False)
class SimCatalogue(MarketCatalogue):
  """Market listings and asset search under `tn engine sim`: the sim accounts and assets
  first, then `engine.toml`'s.

  The sim ones list without the catalogue: when it can't be loaded, their assets keep
  their config names and the others are left out. A sim account hides a configured
  account of the same ID, as it does for `self.sdk`.
  """

  sim: SimConfig = field(kw_only=True)
  """The `[sim]` table whose accounts, markets and assets are listed"""
  symbols_of: 'tuple[Catalogue, dict[str, str]] | None' = field(
    default=None, init=False, repr=False
  )
  """The last catalogue loaded and its `symbol_index`"""

  def __post_init__(self):
    self.accounts = {
      account_id: account
      for account_id, account in self.accounts.items()
      if account_id not in self.sim.accounts
    }

  async def maybe_load(self) -> 'Catalogue | None':
    """The catalogue, or `None` when it can't be loaded."""
    try:
      return await self.load()
    except OSError:
      return None

  def symbols(self, catalogue: 'Catalogue | None') -> dict[str, str]:
    """`symbol_index` of the catalogue, built once per catalogue loaded; empty without."""
    if catalogue is None:
      return {}
    if self.symbols_of is None or self.symbols_of[0] is not catalogue:
      self.symbols_of = (catalogue, symbol_index(catalogue))
    return self.symbols_of[1]

  def has_account(self, account_id: str) -> bool:
    """Whether `listing` knows an account of that ID: a sim or a configured one."""
    return account_id in self.sim.accounts or super().has_account(account_id)

  async def list_accounts(self) -> list[MarketAccount]:
    """The sim accounts with markets, then the accounts the catalogue lists."""
    catalogue = await self.maybe_load()
    others = [] if catalogue is None else market_accounts(self.accounts, catalogue)
    return [*sim_accounts(self.sim), *others]

  async def listing(self, account_id: str) -> MarketListing:
    """Markets of one account.

    Raises:
      KeyError: If no account has that ID.
      OSError: The account isn't a sim one, the catalogue site is unreachable and
        there is no cached copy.
    """
    if (account := self.sim.accounts.get(account_id)) is not None:
      catalogue = await self.maybe_load()
      return sim_listing(account, catalogue, self.symbols(catalogue))
    else:
      return await super().listing(account_id)

  def listed_bases(self, catalogue: 'Catalogue') -> dict[str, list[str]]:
    """The accounts trading each base asset, by asset ID: the sim accounts under their
    `[sim.assets]` names."""
    out = super().listed_bases(catalogue)
    for name, accounts in sim_listed(self.sim).items():
      out[name] = sorted({*out.get(name, []), *accounts})
    return out

  def sim_entry(
    self, name: str, catalogue: 'Catalogue | None', listed: Mapping[str, list[str]]
  ) -> AssetEntry:
    """A `[sim.assets]` asset for the asset picker: its config name as the ID, its
    catalogue counterpart's symbol, name and icon (see `sim_asset`)."""
    asset = sim_asset(name, catalogue, self.symbols(catalogue))
    out = AssetEntry(
      id=name,
      symbol=asset['symbol'],
      name=asset['name'],
      accounts=list(listed.get(name, [])),
    )
    if 'icon' in asset:
      out['icon'] = asset['icon']
    return out

  async def search_assets(
    self, *, query: str = '', limit: int = 20
  ) -> list[AssetEntry]:
    """Assets matching a search: the `[sim.assets]` ones shaped like an asset ID first,
    then the catalogue's (see `assets.search_assets`), or only the sim ones when the
    catalogue can't be loaded."""
    catalogue = await self.maybe_load()
    listed = sim_listed(self.sim) if catalogue is None else self.listed_bases(catalogue)
    needle = query.strip().lower()
    ranked: list[tuple[tuple[int, int, str, str], AssetEntry]] = []
    for name in self.sim.assets:
      if not ASSET_ID.match(name):
        continue
      entry = self.sim_entry(name, catalogue, listed)
      held = len(entry['accounts'])
      if needle:
        rank = match_rank(
          needle, asset_id=name, symbol=entry['symbol'], name=entry['name']
        )
      else:
        rank = 0 if held else None
      if rank is not None:
        ranked.append(((rank, -held, entry['name'].lower(), name), entry))
    ranked.sort(key=lambda item: item[0])
    found = [entry for _, entry in ranked]
    if catalogue is not None:
      ids = {entry['id'] for entry in found}
      more = await super().search_assets(query=query, limit=limit)
      found.extend(entry for entry in more if entry['id'] not in ids)
    return found[: max(0, min(limit, SEARCH_LIMIT))]

  async def find_asset(self, asset_id: str) -> AssetEntry | None:
    """One asset by ID: a `[sim.assets]` one by its name, even without the catalogue,
    or else a catalogue one (see `assets.find_asset`).

    Raises:
      OSError: The asset isn't a sim one, the catalogue site is unreachable and there
        is no cached copy.
    """
    if asset_id in self.sim.assets:
      catalogue = await self.maybe_load()
      listed = (
        sim_listed(self.sim) if catalogue is None else self.listed_bases(catalogue)
      )
      return self.sim_entry(asset_id, catalogue, listed)
    else:
      return await super().find_asset(asset_id)
