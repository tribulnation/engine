// Catalogue asset IDs: the asset picker, and the asset a form is about.

import type { Readable } from 'svelte/store'
import { fetchAsset, fetchAssets, ApiError } from './api'
import type { MarketAccount, MarketEntry, MarketExchange } from './markets'
import type { FormField } from './types'

/** JSON-schema `format` of `AssetId` params (`manager/assets.py`). */
export const ASSET_ID_FORMAT = 'asset-id'

/** The shape of an asset ID (`manager/assets.py`'s `ASSET_ID`): `bitcoin`, `usd-coin`, the sim's `btc`. */
export const ASSET_ID = /^[a-z0-9][a-z0-9_-]{0,47}$/

/** A catalogue asset, as `GET /api/assets` lists it. */
export type AssetEntry = {
  /** Catalogue asset ID, e.g. `bitcoin` */
  id: string
  symbol: string
  name: string
  icon?: string
  /** Accounts with an active market of the asset, by ID */
  accounts: string[]
}

/** "Bitcoin · BTC"; just the name when the symbol says the same. */
export function assetLabel(asset: Pick<AssetEntry, 'name' | 'symbol'>): string {
  return asset.name.toLowerCase() === asset.symbol.toLowerCase() ? asset.name : `${asset.name} · ${asset.symbol}`
}

/**
 * The asset a form is about: the value of its first top-level `AssetId` field, once it is
 * shaped like one; null without.
 */
export function formAsset(fields: FormField[], values: Record<string, unknown>): string | null {
  const f = fields.find(f => f.type === 'asset')
  const v = f ? values[f.key] ?? f.default : undefined
  return typeof v === 'string' && ASSET_ID.test(v) ? v : null
}

/**
 * The field a new class stack takes its name from: its params' required top-level `AssetId`
 * (a hedge group is named after its asset); null when there is none, or more than one.
 */
export function nameField(fields: FormField[]): FormField | null {
  const assets = fields.filter(f => f.type === 'asset' && f.required)
  return assets.length === 1 ? assets[0] : null
}

/** The context key of a form's asset (`formAsset`), a store its market pickers read. */
export const FORM_ASSET = Symbol('form asset')
export type FormAsset = Readable<string | null>

/** Items with `first` ones ahead, each part in its own order. */
function firstOf<T>(items: readonly T[], first: (item: T) => boolean): T[] {
  return [...items.filter(first), ...items.filter(x => !first(x))]
}

/** Markets of the asset (by their base) first. */
export function assetMarketsFirst(markets: readonly MarketEntry[], asset: string | null): MarketEntry[] {
  return asset ? firstOf(markets, m => m.base === asset) : [...markets]
}

/** Exchanges with a market of the asset first. */
export function assetExchangesFirst(exchanges: readonly MarketExchange[], asset: string | null): MarketExchange[] {
  return asset ? firstOf(exchanges, e => e.markets.some(m => m.base === asset)) : [...exchanges]
}

/** Accounts that trade the asset first. */
export function assetAccountsFirst(accounts: readonly MarketAccount[], entry: AssetEntry | null): MarketAccount[] {
  return entry ? firstOf(accounts, a => entry.accounts.includes(a.id)) : [...accounts]
}

// An asset's entry changes at most daily, so each is fetched once per page load; one the
// catalogue lacks is null. Failed requests are evicted so the next attempt retries.
const entries = new Map<string, Promise<AssetEntry | null>>()

/** One asset by ID; null when the catalogue doesn't have it. */
export function loadAsset(id: string): Promise<AssetEntry | null> {
  let entry = entries.get(id)
  if (entry === undefined) {
    const p = fetchAsset(id).catch(e => {
      if (e instanceof ApiError && e.status === 404) return null
      throw e
    })
    p.catch(() => { if (entries.get(id) === p) entries.delete(id) })
    entries.set(id, p)
    entry = p
  }
  return entry
}

/** Assets matching a search, best first; without a query, the ones the accounts trade. */
export function searchAssets(q: string): Promise<AssetEntry[]> {
  return fetchAssets(q.trim())
}
