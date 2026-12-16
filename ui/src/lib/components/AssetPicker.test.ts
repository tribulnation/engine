// @vitest-environment jsdom
// The asset picker against a fake engine, and the market picker of a form about an asset.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { readable } from 'svelte/store'
import AssetPicker from './AssetPicker.svelte'
import MarketPicker from './MarketPicker.svelte'
import { FORM_ASSET } from '$lib/assets'
import type { AssetEntry } from '$lib/assets'
import type { MarketAccount, MarketListing } from '$lib/markets'
import { fakeEngine, settle } from '$lib/testing'
import type { Call } from '$lib/testing'

const realFetch = globalThis.fetch

const BITCOIN: AssetEntry = { id: 'bitcoin', symbol: 'BTC', name: 'Bitcoin', icon: 'https://catalogue.test/btc.svg', accounts: ['dydx', 'hl'] }
const WRAPPED: AssetEntry = { id: 'wrapped-bitcoin', symbol: 'WBTC', name: 'Wrapped Bitcoin', accounts: [] }
const PURR: AssetEntry = { id: 'purr', symbol: 'PURR', name: 'Purr', accounts: ['hl'] }
const ASSETS = [BITCOIN, WRAPPED, PURR]

const ACCOUNTS: MarketAccount[] = [
  { id: 'aster', venue: 'aster', platform: 'aster', name: 'Aster', testnet: false },
  { id: 'dydx', venue: 'dydx', platform: 'dydx', name: 'dYdX', testnet: false },
  { id: 'hl', venue: 'hyperliquid', platform: 'hyperliquid', name: 'Hyperliquid', testnet: false },
]
const HL: MarketListing = {
  exchanges: [
    { id: 'spot', kind: 'spot', markets: [{ id: 'PURR/USDC:0', base: 'purr', quote: 'usd-coin', multiplier: '1' }] },
    {
      id: '', kind: 'perp', markets: [
        { id: 'ETH', base: 'ethereum', quote: 'usd-coin', multiplier: '1' },
        { id: 'PURR', base: 'purr', quote: 'usd-coin', multiplier: '1' },
        { id: 'BTC', base: 'bitcoin', quote: 'usd-coin', multiplier: '1' },
      ],
    },
  ],
  assets: {
    bitcoin: { symbol: 'BTC', name: 'Bitcoin' }, ethereum: { symbol: 'ETH', name: 'Ethereum' },
    purr: { symbol: 'PURR', name: 'Purr' }, 'usd-coin': { symbol: 'USDC', name: 'USD Coin' },
  },
}

let target: HTMLElement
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
    return { status: 404, json: { detail: `no ${c.path}` } }
  })
})

afterEach(() => {
  target?.remove()
  globalThis.fetch = realFetch
})

function mountPicker(value: string) {
  target = document.createElement('div')
  document.body.appendChild(target)
  const changes: string[] = []
  const picker = new AssetPicker({ target, props: { id: 'asset', value } })
  picker.$on('change', e => changes.push(e.detail))
  return changes
}

function button(text: string): HTMLButtonElement {
  const b = [...target.querySelectorAll('button')].find(b => b.textContent?.trim() === text)
  if (!b) throw new Error(`no button ${text}`)
  return b
}

async function type(input: HTMLInputElement, value: string) {
  input.value = value
  input.dispatchEvent(new Event('input'))
  await settle()
}

/** Wait out the search debounce. */
async function searched() {
  await new Promise(r => setTimeout(r, 200))
  await settle()
}

const rows = () => [...target.querySelectorAll('.sl-item')].map(r => r.textContent?.replace(/\s+/g, ' ').trim())

describe('AssetPicker', () => {
  it('names a catalogued ID with its icon, symbol and name', async () => {
    mountPicker('bitcoin')
    await settle()
    expect(target.querySelector('.ap-named')?.textContent).toBe('Bitcoin·BTC')
    expect(target.querySelector<HTMLImageElement>('.ap-icon img')?.src).toBe(BITCOIN.icon)
  })

  it('keeps an uncatalogued ID as typed, with a quiet note', async () => {
    const changes = mountPicker('')
    expect(target.querySelector('.ap-named')).toBeNull()
    await type(target.querySelector<HTMLInputElement>('#asset')!, 'btc')
    expect(changes).toEqual(['btc'])
    expect(target.querySelector('.ap-unknown')?.textContent).toBe('Not in the catalogue: kept as typed')
    expect(target.querySelector('#asset.invalid')).toBeNull()
  })

  it('doesn\'t look up text that isn\'t shaped like an ID', async () => {
    mountPicker('')
    await type(target.querySelector<HTMLInputElement>('#asset')!, 'BTC')
    expect(calls.filter(c => c.path.startsWith('/assets/'))).toHaveLength(0)
    expect(target.querySelector('.ap-named')).toBeNull()
  })

  it('lists the traded assets, searches by name or symbol, and picks one', async () => {
    const changes = mountPicker('')
    button('Browse').click()
    await searched()
    // Bitcoin has an icon; Purr has none, so its initial stands in.
    expect(rows()).toEqual(['Bitcoin BTC bitcoin', 'P Purr PURR purr'])
    const search = target.querySelector<HTMLInputElement>('.ap-panel input')!
    await type(search, 'wbtc')
    await searched()
    expect(calls.filter(c => c.path === '/assets').map(c => c.query.q)).toEqual([undefined, 'wbtc'])
    expect(rows()).toEqual(['W Wrapped Bitcoin WBTC wrapped-bitcoin'])
    ;(target.querySelector('.sl-item') as HTMLButtonElement).click()
    await settle()
    expect(changes).toEqual(['wrapped-bitcoin'])
    expect(target.querySelector('.ap-panel')).toBeNull()
    expect(target.querySelector<HTMLInputElement>('#asset')!.value).toBe('wrapped-bitcoin')
  })
})

describe('MarketPicker in a form about an asset', () => {
  function mountMarket(asset: string | null) {
    target = document.createElement('div')
    document.body.appendChild(target)
    new MarketPicker({ target, props: { id: 'market', value: '' }, context: new Map([[FORM_ASSET, readable(asset)]]) })
  }

  async function browse() {
    button('Browse').click()
    await settle()
  }

  async function pickRow(text: string) {
    const row = [...target.querySelectorAll<HTMLButtonElement>('.sl-item')].find(r => r.textContent?.includes(text))
    if (!row) throw new Error(`no row ${text}: ${rows().join(' | ')}`)
    row.click()
    await settle()
  }

  it('lists the accounts, market types and markets of the asset first', async () => {
    mountMarket('purr')
    await browse()
    expect(rows()).toEqual(['H Hyperliquid hl', 'A Aster aster', 'D dYdX dydx'])
    await pickRow('Hyperliquid')
    expect(rows().map(r => r?.split(' ')[1])).toEqual(['Spot', 'Perpetuals'])
    await pickRow('Perpetuals')
    expect(rows().map(r => r?.split(' ').at(-1))).toEqual(['PURR', 'ETH', 'BTC'])
  })

  it('keeps the catalogue order outside such a form, or before the asset is known', async () => {
    mountMarket(null)
    await browse()
    expect(rows()).toEqual(['A Aster aster', 'D dYdX dydx', 'H Hyperliquid hl'])
    await pickRow('Hyperliquid')
    await pickRow('Perpetuals')
    expect(rows().map(r => r?.split(' ').at(-1))).toEqual(['ETH', 'PURR', 'BTC'])
  })

  it('still takes an uncatalogued asset\'s markets in order, any of them pickable', async () => {
    mountMarket('btc')
    await browse()
    expect(rows()).toEqual(['A Aster aster', 'D dYdX dydx', 'H Hyperliquid hl'])
    await pickRow('Hyperliquid')
    await pickRow('Perpetuals')
    await pickRow('ETH')
    expect(target.querySelector<HTMLInputElement>('#market')!.value).toBe('hl::ETH')
  })
})
