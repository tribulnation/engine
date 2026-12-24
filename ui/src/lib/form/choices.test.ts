// @vitest-environment jsdom
// The choices of a market, an account and an asset cell, against a fake engine's catalogue.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { AssetEntry } from '$lib/assets'
import type { MarketAccount, MarketListing } from '$lib/markets'
import { fakeEngine } from '$lib/testing'
import type { Call } from '$lib/testing'
import type { FormField } from '$lib/types'
import { choiceType, choices } from './choices'

const realFetch = globalThis.fetch

const BITCOIN: AssetEntry = { id: 'bitcoin', symbol: 'BTC', name: 'Bitcoin', icon: 'https://catalogue.test/btc.svg', accounts: ['dydx', 'hl'] }
const WRAPPED: AssetEntry = { id: 'wrapped-bitcoin', symbol: 'WBTC', name: 'Wrapped Bitcoin', accounts: [] }
const PURR: AssetEntry = { id: 'purr', symbol: 'PURR', name: 'Purr', accounts: ['hl'] }
const ASSETS = [BITCOIN, WRAPPED, PURR]

const ACCOUNTS: MarketAccount[] = [
  { id: 'aster', venue: 'aster', platform: 'aster', name: 'Aster', testnet: false },
  { id: 'dydx', venue: 'dydx', platform: 'dydx', name: 'dYdX', testnet: false },
  { id: 'hl', venue: 'hyperliquid', platform: 'hyperliquid', name: 'Hyperliquid', testnet: false, icon: 'hl.svg' },
]
const HL: MarketListing = {
  exchanges: [
    { id: 'spot', kind: 'spot', markets: [{ id: 'PURR/USDC:0', base: 'purr', quote: 'usd-coin', multiplier: '1' }] },
    {
      id: '', kind: 'perp', markets: [
        { id: 'ETH', base: 'ethereum', quote: 'usd-coin', multiplier: '1' },
        { id: 'PURR', base: 'purr', quote: 'usd-coin', multiplier: '1' },
        { id: 'kBTC', base: 'bitcoin', quote: 'usd-coin', multiplier: '1000' },
      ],
    },
  ],
  assets: {
    bitcoin: { symbol: 'BTC', name: 'Bitcoin' }, ethereum: { symbol: 'ETH', name: 'Ethereum' },
    purr: { symbol: 'PURR', name: 'Purr' }, 'usd-coin': { symbol: 'USDC', name: 'USD Coin' },
  },
}

let calls: Call[]

beforeEach(() => {
  calls = fakeEngine(c => {
    if (c.path === '/assets') {
      const q = (c.query.q ?? '').toLowerCase()
      return { json: q ? ASSETS.filter(a => [a.id, a.symbol, a.name].some(t => t.toLowerCase().includes(q))) : [BITCOIN, PURR] }
    }
    if (c.path.startsWith('/assets/')) {
      const found = ASSETS.find(a => a.id === c.path.slice('/assets/'.length))
      return found ? { json: found } : { status: 404, json: { detail: 'not catalogued' } }
    }
    if (c.path === '/markets') return { json: ACCOUNTS }
    if (c.path === '/markets/hl') return { json: HL }
    // An account whose listing does not load is left out; the others still list.
    return { status: 404, json: { detail: `no ${c.path}` } }
  })
})

afterEach(() => {
  globalThis.fetch = realFetch
})

const f = (type: FormField['type'], item?: FormField['item']): FormField => ({ key: 'x', title: 'X', type, item, enum: [], default: undefined, required: true })
const values = async (field: FormField, text = '', asset: string | null = null) => (await choices(field, text, asset)).map(o => o.value)

describe('which cells have choices', () => {
  it('are those of a market, a market spec, an exchange, an account or an asset, and lists of their ids', () => {
    expect(choiceType(f('market'))).toBe('market')
    expect(choiceType(f('array', 'market'))).toBe('market')
    expect(choiceType(f('market-spec'))).toBe('market-spec')
    // A list of market specs offers the markets too, one after the other.
    expect(choiceType(f('array', 'market-spec'))).toBe('market-spec')
    expect(choiceType(f('asset'))).toBe('asset')
    expect(choiceType(f('string'))).toBeNull()
    expect(choiceType(f('number'))).toBeNull()
  })
})

describe('an asset cell', () => {
  it('lists the traded assets, and searches the catalogue by name or symbol', async () => {
    expect(await choices(f('asset'), '', null)).toEqual([
      { value: 'bitcoin', note: 'Bitcoin · BTC', icons: [{ src: BITCOIN.icon, label: 'BTC' }] },
      { value: 'purr', note: 'Purr', icons: [{ src: undefined, label: 'PURR' }] },
    ])
    expect(await values(f('asset'), 'wbtc')).toEqual(['wrapped-bitcoin'])
    expect(calls.filter(c => c.path === '/assets').map(c => c.query.q)).toEqual([undefined, 'wbtc'])
  })
})

describe('a market cell', () => {
  it('lists every market by its id, with its pair, kind and venue beside it', async () => {
    const all = await choices(f('market'), '', null)
    expect(all.map(o => o.value)).toEqual(['hl:spot:PURR/USDC:0', 'hl::ETH', 'hl::PURR', 'hl::kBTC'])
    expect(all[1]).toEqual({ value: 'hl::ETH', note: 'ETH/USDC perp, Hyperliquid', icons: [{ src: undefined, label: 'ETH' }, { src: 'hl.svg', label: 'Hyperliquid' }] })
  })

  it('narrows as one types, by id, pair or venue', async () => {
    expect(await values(f('market'), 'purr')).toEqual(['hl:spot:PURR/USDC:0', 'hl::PURR'])
    expect(await values(f('market'), 'perp eth')).toEqual(['hl::ETH'])
    expect(await values(f('market'), 'zzz')).toEqual([])
  })

  it('puts the markets of the form\'s asset first; any other can still be picked', async () => {
    expect(await values(f('market'), '', 'purr')).toEqual(['hl:spot:PURR/USDC:0', 'hl::PURR', 'hl::ETH', 'hl::kBTC'])
    expect(await values(f('market'), '', 'bitcoin')).toEqual(['hl::kBTC', 'hl:spot:PURR/USDC:0', 'hl::ETH', 'hl::PURR'])
    // An asset the catalogue does not have changes nothing.
    expect(await values(f('market'), '', 'btc')).toEqual(['hl:spot:PURR/USDC:0', 'hl::ETH', 'hl::PURR', 'hl::kBTC'])
  })

  it('takes the catalogue\'s multiplier with a market spec', async () => {
    expect(await values(f('market-spec'), 'kbtc')).toEqual(['hl::kBTC x1000'])
    expect(await values(f('market-spec'), 'eth')).toEqual(['hl::ETH'])
  })
})

describe('an account and an exchange cell', () => {
  it('list the accounts, those that trade the form\'s asset first', async () => {
    expect(await values(f('account'))).toEqual(['aster', 'dydx', 'hl'])
    expect(await values(f('account'), '', 'purr')).toEqual(['hl', 'aster', 'dydx'])
  })

  it('list each account\'s exchanges by id', async () => {
    const all = await choices(f('exchange'), '', null)
    expect(all.map(o => [o.value, o.note])).toEqual([['hl:spot', 'Spot, Hyperliquid'], ['hl:', 'Perpetuals, Hyperliquid']])
  })
})
