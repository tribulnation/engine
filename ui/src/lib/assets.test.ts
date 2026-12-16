import { afterEach, describe, expect, it } from 'vitest'
import {
  ASSET_ID, ASSET_ID_FORMAT, assetAccountsFirst, assetExchangesFirst, assetLabel, assetMarketsFirst, formAsset,
  loadAsset, nameField,
} from './assets'
import type { AssetEntry } from './assets'
import type { MarketAccount, MarketEntry, MarketExchange } from './markets'
import type { FormField, Process, ProcessSchema } from './types'
import { formFields } from './utils'
import { fakeEngine } from './testing'
import hedgeGroupSchema from './fixtures/market-group-schema.json'

const realFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = realFetch })

function fields(properties: Record<string, unknown>, required: string[] = []): FormField[] {
  return formFields({ schema: { properties, required } as unknown as ProcessSchema } as Process)
}

const asset = { type: 'string', format: ASSET_ID_FORMAT, title: 'Asset' }

describe('ASSET_ID', () => {
  it('takes catalogue IDs and uncatalogued ones of the same shape, as the engine does', () => {
    for (const id of ['bitcoin', 'usd-coin', 'btc', 'pepe_1000', 'a'.repeat(48)]) expect(ASSET_ID.test(id)).toBe(true)
    for (const id of ['', 'BTC', '-btc', 'hl::BTC', 'a'.repeat(49)]) expect(ASSET_ID.test(id)).toBe(false)
  })
})

describe('assetLabel', () => {
  it('names an asset with its symbol, once when they say the same', () => {
    expect(assetLabel({ name: 'Bitcoin', symbol: 'BTC' })).toBe('Bitcoin · BTC')
    expect(assetLabel({ name: 'Purr', symbol: 'PURR' })).toBe('Purr')
  })
})

describe('formAsset', () => {
  it('reads the first top-level asset field, or its default', () => {
    const f = fields({ name: { type: 'string' }, asset, other: asset })
    expect(f[1].type).toBe('asset')
    expect(formAsset(f, { asset: 'bitcoin', other: 'ethereum' })).toBe('bitcoin')
    expect(formAsset(fields({ asset: { ...asset, default: 'purr' } }), {})).toBe('purr')
  })

  it('is null without an asset field, or before the value is shaped like an ID', () => {
    expect(formAsset(fields({ name: { type: 'string' } }), { name: 'bitcoin' })).toBeNull()
    expect(formAsset(fields({ asset }), {})).toBeNull()
    expect(formAsset(fields({ asset }), { asset: 'BTC' })).toBeNull()
  })

  it('finds the market group\'s asset', () => {
    const f = formFields({ schema: hedgeGroupSchema as unknown as ProcessSchema } as Process)
    expect(formAsset(f, { asset: 'bitcoin' })).toBe('bitcoin')
  })
})

describe('nameField', () => {
  it('is the one required top-level asset field', () => {
    expect(nameField(fields({ asset, size: { type: 'number' } }, ['asset']))?.key).toBe('asset')
    const f = formFields({ schema: hedgeGroupSchema as unknown as ProcessSchema } as Process)
    expect(nameField(f)?.key).toBe('asset')
  })

  it('is none for an optional asset, or two of them', () => {
    expect(nameField(fields({ asset }))).toBeNull()
    expect(nameField(fields({ asset, other: asset }, ['asset', 'other']))).toBeNull()
    expect(nameField(fields({ name: { type: 'string' } }, ['name']))).toBeNull()
  })
})

describe('asset first', () => {
  const market = (id: string, base: string): MarketEntry => ({ id, base, quote: 'usd-coin', multiplier: '1' })
  const markets = [market('ETH', 'ethereum'), market('BTC', 'bitcoin'), market('SOL', 'solana'), market('kBTC', 'bitcoin')]

  it('puts the asset\'s markets first, each part in its order', () => {
    expect(assetMarketsFirst(markets, 'bitcoin').map(m => m.id)).toEqual(['BTC', 'kBTC', 'ETH', 'SOL'])
    expect(assetMarketsFirst(markets, null).map(m => m.id)).toEqual(['ETH', 'BTC', 'SOL', 'kBTC'])
    expect(assetMarketsFirst(markets, 'dogecoin').map(m => m.id)).toEqual(['ETH', 'BTC', 'SOL', 'kBTC'])
  })

  it('puts the exchanges that list the asset first', () => {
    const exchanges: MarketExchange[] = [
      { id: 'spot', kind: 'spot', markets: [market('ETH/USDC', 'ethereum')] },
      { id: '', kind: 'perp', markets },
    ]
    expect(assetExchangesFirst(exchanges, 'bitcoin').map(e => e.kind)).toEqual(['perp', 'spot'])
    expect(assetExchangesFirst(exchanges, null).map(e => e.kind)).toEqual(['spot', 'perp'])
  })

  it('puts the accounts that trade the asset first', () => {
    const account = (id: string): MarketAccount => ({ id, venue: id, platform: id, name: id, testnet: false })
    const accounts = [account('aster'), account('dydx'), account('hl')]
    const bitcoin: AssetEntry = { id: 'bitcoin', symbol: 'BTC', name: 'Bitcoin', accounts: ['hl', 'dydx'] }
    expect(assetAccountsFirst(accounts, bitcoin).map(a => a.id)).toEqual(['dydx', 'hl', 'aster'])
    expect(assetAccountsFirst(accounts, null).map(a => a.id)).toEqual(['aster', 'dydx', 'hl'])
  })
})

describe('loadAsset', () => {
  it('asks once per asset, and an uncatalogued one is null', async () => {
    const calls = fakeEngine(c => c.path === '/assets/bitcoin'
      ? { json: { id: 'bitcoin', symbol: 'BTC', name: 'Bitcoin', accounts: [] } }
      : { status: 404, json: { detail: 'not catalogued' } })
    expect((await loadAsset('bitcoin'))?.name).toBe('Bitcoin')
    expect(await loadAsset('btc')).toBeNull()
    await loadAsset('bitcoin')
    expect(calls.map(c => c.path)).toEqual(['/assets/bitcoin', '/assets/btc'])
  })

  it('asks again after a failure', async () => {
    let fail = true
    const calls = fakeEngine(() => fail
      ? { status: 503, json: { detail: 'Catalogue unavailable' } }
      : { json: { id: 'purr', symbol: 'PURR', name: 'Purr', accounts: ['hl'] } })
    await expect(loadAsset('purr')).rejects.toThrow('Catalogue unavailable')
    fail = false
    expect((await loadAsset('purr'))?.accounts).toEqual(['hl'])
    expect(calls).toHaveLength(2)
  })
})
