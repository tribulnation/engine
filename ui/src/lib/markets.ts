// Market IDs and the catalogue-backed listings behind the market picker.

import { fetchMarketAccounts, fetchMarketListing } from './api'

/** JSON-schema `format` of `AccountId` params (`manager/markets.py`). */
export const ACCOUNT_ID_FORMAT = 'account-id'
/** JSON-schema `format` of `ExchangeId` params (`manager/markets.py`). */
export const EXCHANGE_ID_FORMAT = 'exchange-id'
/** JSON-schema `format` of `MarketId` params (`manager/markets.py`). */
export const MARKET_ID_FORMAT = 'market-id'
/** JSON-schema `format` of the `MarketSpec` object schema (`manager/markets.py`). */
export const MARKET_SPEC_FORMAT = 'market-spec'

/** The SDK's market kinds (`tribulnation.sdk.market.MarketKind`). */
export type MarketKind = 'spot' | 'margin' | 'perp'

/** An account the picker builds market IDs for: one of engine.toml's. */
export type MarketAccount = {
  id: string
  venue: string
  /** Catalogue platform its markets are listed from */
  platform: string
  name: string
  /** Testnet accounts list their mainnet markets */
  testnet: boolean
  icon?: string
}

export type MarketAsset = {
  symbol: string
  name: string
  icon?: string
}

export type MarketEntry = {
  /** Market ID within its exchange */
  id: string
  /** Base asset ID, a key of `MarketListing.assets` */
  base: string
  /** Quote asset ID, a key of `MarketListing.assets` */
  quote: string
  /** Base asset units per unit of the market's quantity, a decimal string (e.g. `1000` for kPEPE) */
  multiplier: string
  url?: string
}

export type MarketExchange = {
  /** SDK exchange ID, empty for a venue's default exchange */
  id: string
  kind: MarketKind
  markets: MarketEntry[]
}

export type MarketListing = {
  exchanges: MarketExchange[]
  assets: Record<string, MarketAsset>
}

/** The two segments of `<account_id>:<exchange_id>`. */
export type ExchangeRef = {
  account: string
  exchange: string
}

export function formatExchangeId({ account, exchange }: ExchangeRef): string {
  return `${account}:${exchange}`
}

/** Split an exchange ID; the exchange segment may be empty but has no further colons. */
export function parseExchangeId(id: string): ExchangeRef | null {
  const first = id.indexOf(':')
  if (first <= 0 || id.indexOf(':', first + 1) >= 0) return null
  return { account: id.slice(0, first), exchange: id.slice(first + 1) }
}

/** The three segments of `<account_id>:<exchange_id>:<market_id>`. */
export type MarketRef = {
  account: string
  exchange: string
  market: string
}

export function formatMarketId({ account, exchange, market }: MarketRef): string {
  return `${account}:${exchange}:${market}`
}

/** Split a market ID; the market segment may itself contain colons. */
export function parseMarketId(id: string): MarketRef | null {
  const first = id.indexOf(':')
  const second = first < 0 ? -1 : id.indexOf(':', first + 1)
  if (first <= 0 || second < 0 || second === id.length - 1) return null
  return {
    account: id.slice(0, first),
    exchange: id.slice(first + 1, second),
    market: id.slice(second + 1),
  }
}

/** A `MarketSpec` param as the form sends it; a blank multiplier is left out (1). */
export type MarketSpecValue = {
  market: string
  multiplier?: string
}

/** The market and multiplier text of a `MarketSpec` form value, or of a plain market ID. */
export function parseMarketSpec(value: unknown): { market: string, multiplier: string } {
  if (typeof value === 'string') return { market: value, multiplier: '' }
  if (typeof value !== 'object' || value === null) return { market: '', multiplier: '' }
  const spec = value as Record<string, unknown>
  return {
    market: typeof spec.market === 'string' ? spec.market : '',
    multiplier: spec.multiplier != null ? String(spec.multiplier) : '',
  }
}

/** The form value of a market and multiplier text: empty when both are. */
export function formatMarketSpec(market: string, multiplier: string): MarketSpecValue | '' {
  const m = multiplier.trim()
  if (market === '' && m === '') return ''
  return m === '' ? { market } : { market, multiplier: m }
}

/** Whether a catalogue multiplier is worth showing: anything but 1. */
export function hasMultiplier(market: MarketEntry): boolean {
  return Number(market.multiplier) !== 1
}

const KIND_LABEL: Record<MarketKind, string> = { spot: 'Spot', margin: 'Spot Margin', perp: 'Perpetuals' }

/** "Perpetuals", or "Perpetuals · xyz" when the exchange ID says more than its kind. */
export function exchangeLabel(exchange: MarketExchange): string {
  const label = KIND_LABEL[exchange.kind]
  const generic = exchange.id === '' || exchange.id === 'spot' || exchange.id === 'margin' || exchange.id === 'perp'
  return generic ? label : `${label} · ${exchange.id}`
}

/** "BTC/USDC", from the listing's asset symbols. */
export function marketPair(market: MarketEntry, assets: Record<string, MarketAsset>): string {
  const base = assets[market.base]?.symbol ?? market.base
  const quote = assets[market.quote]?.symbol ?? market.quote
  return `${base}/${quote}`
}

const KIND_SHORT: Record<MarketKind, string> = { spot: 'spot', margin: 'margin', perp: 'perp' }

/** What an ID names, in the catalogue's words: the venue, and for a market its pair and kind. */
export type MarketName = {
  /** The account's venue name, e.g. `Hyperliquid` */
  venue: string
  icon?: string
  /** `BTC/USDC`, once the account's listing has the market */
  pair?: string
  /** `perp`, `spot` or `margin` */
  kind?: string
}

/**
 * The name of an account, exchange or market ID, from the accounts and the listings loaded so
 * far; null for an ID of no known account. The pair is left out while the listing lacks the market.
 */
export function marketName(id: string, accounts: MarketAccount[], listings: Record<string, MarketListing | undefined> = {}): MarketName | null {
  const first = id.indexOf(':')
  const account = accounts.find(a => a.id === (first < 0 ? id : id.slice(0, first)))
  if (!account) return null
  const name: MarketName = { venue: account.name, icon: account.icon }
  const ref = parseMarketId(id)
  const exchange = ref && listings[account.id]?.exchanges.find(e => e.id === ref.exchange)
  const market = ref && exchange ? exchange.markets.find(m => m.id === ref.market) : undefined
  if (exchange && market) {
    name.pair = marketPair(market, listings[account.id]!.assets)
    name.kind = KIND_SHORT[exchange.kind]
  }
  return name
}

export function accountTerms(account: MarketAccount): string[] {
  return [account.name, account.id, account.venue]
}

export function exchangeTerms(exchange: MarketExchange): string[] {
  return [exchangeLabel(exchange), exchange.id, exchange.kind]
}

/** Search terms of a market: its ID, base and quote symbols, and base name. */
export function marketTerms(
  assets: Record<string, MarketAsset>,
): (market: MarketEntry) => string[] {
  return market => [
    market.id,
    assets[market.base]?.symbol ?? market.base,
    assets[market.quote]?.symbol ?? market.quote,
    assets[market.base]?.name ?? '',
  ]
}

// Listings change at most daily, so each is fetched once per page load. Failed
// requests are evicted so the next attempt retries.
let accounts: Promise<MarketAccount[]> | null = null
const listings = new Map<string, Promise<MarketListing>>()

export function loadMarketAccounts(): Promise<MarketAccount[]> {
  if (accounts === null) {
    const p = fetchMarketAccounts()
    p.catch(() => { if (accounts === p) accounts = null })
    accounts = p
  }
  return accounts
}

export function loadMarketListing(account: string): Promise<MarketListing> {
  let listing = listings.get(account)
  if (listing === undefined) {
    const p = fetchMarketListing(account)
    p.catch(() => { if (listings.get(account) === p) listings.delete(account) })
    listings.set(account, p)
    listing = p
  }
  return listing
}
