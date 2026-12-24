// The choices of a market, exchange, account or asset param, from the engine's catalogue. This list is the only place
// of the form that knows what a market is, and the only one that shows catalogue icons.

import { assetAccountsFirst, assetLabel, loadAsset, searchAssets } from '$lib/assets'
import type { AssetEntry } from '$lib/assets'
import { exchangeLabel, formatExchangeId, formatMarketId, hasMultiplier, loadMarketAccounts, loadMarketListing, marketPair } from '$lib/markets'
import type { MarketAccount, MarketListing } from '$lib/markets'
import type { FormField } from '$lib/types'
import { matching } from './text'
import type { Option } from './text'

/** The catalogue type a field's choices are of; null for a field without any. */
export function choiceType(f: FormField): 'market' | 'market-spec' | 'exchange' | 'account' | 'asset' | null {
  const t = f.type === 'array' && f.item ? f.item : f.type
  return t === 'market' || t === 'market-spec' || t === 'exchange' || t === 'account' || t === 'asset' ? t : null
}

type Listed = { account: MarketAccount, listing: MarketListing }

/** Every account with its listing; an account whose listing does not load is left out. */
async function listings(accounts: MarketAccount[]): Promise<Listed[]> {
  const all = await Promise.allSettled(accounts.map(a => loadMarketListing(a.id)))
  return all.flatMap((r, i) => r.status === 'fulfilled' ? [{ account: accounts[i], listing: r.value }] : [])
}

const venue = (a: MarketAccount) => ({ src: a.icon, label: a.name })

/**
 * The choices that answer `text` for a field, best first. In a form about one asset (`asset`), the accounts that trade
 * it and its markets come first; every other one can still be picked.
 */
export async function choices(f: FormField, text: string, asset: string | null): Promise<Option[]> {
  const type = choiceType(f)
  if (!type) return []
  if (type === 'asset') {
    const found = await searchAssets(text)
    return found.map(a => ({ value: a.id, note: assetLabel(a), icons: [{ src: a.icon, label: a.symbol }] }))
  }
  const entry: AssetEntry | null = asset ? await loadAsset(asset).catch(() => null) : null
  const accounts = assetAccountsFirst(await loadMarketAccounts(), entry)
  if (type === 'account') {
    return matching(accounts.map(a => ({ value: a.id, note: a.name, icons: [venue(a)] })), text)
  }
  const listed = await listings(accounts)
  if (type === 'exchange') {
    return matching(listed.flatMap(({ account, listing }) => listing.exchanges.map(e => ({
      value: formatExchangeId({ account: account.id, exchange: e.id }), note: `${exchangeLabel(e)}, ${account.name}`, icons: [venue(account)],
    }))), text)
  }
  const markets = listed.flatMap(({ account, listing }) => listing.exchanges.flatMap(e => e.markets.map(m => {
    const id = formatMarketId({ account: account.id, exchange: e.id, market: m.id })
    const base = listing.assets[m.base]
    return {
      mine: m.base === asset,
      // A spec takes the catalogue's multiplier with the market.
      value: type === 'market-spec' && hasMultiplier(m) ? `${id} x${m.multiplier}` : id,
      note: `${marketPair(m, listing.assets)} ${e.kind}, ${account.name}`,
      icons: [{ src: base?.icon, label: base?.symbol ?? m.base }, venue(account)],
    }
  })))
  const ordered = asset ? [...markets.filter(m => m.mine), ...markets.filter(m => !m.mine)] : markets
  return matching(ordered.map(({ mine: _, ...o }) => o), text)
}
