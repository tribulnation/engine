import { describe, expect, it } from 'vitest'
import { exchangeLabel, marketName, type MarketAccount, type MarketExchange, type MarketListing } from './markets'

function exchange(id: string, kind: MarketExchange['kind']): MarketExchange {
  return { id, kind, markets: [] }
}

describe('exchangeLabel', () => {
  it('names an exchange by its kind', () => {
    expect(exchangeLabel(exchange('spot', 'spot'))).toBe('Spot')
    expect(exchangeLabel(exchange('margin', 'margin'))).toBe('Spot Margin')
    expect(exchangeLabel(exchange('', 'perp'))).toBe('Perpetuals')
  })

  it('adds an exchange ID that says more than its kind', () => {
    expect(exchangeLabel(exchange('xyz', 'perp'))).toBe('Perpetuals · xyz')
    expect(exchangeLabel(exchange('isolated', 'margin'))).toBe('Spot Margin · isolated')
  })
})

describe('marketName', () => {
  const accounts: MarketAccount[] = [{ id: 'hl', venue: 'hyperliquid', platform: 'hyperliquid', name: 'Hyperliquid', testnet: false, icon: 'hl.svg' }]
  const listing: MarketListing = {
    exchanges: [{ id: 'perp', kind: 'perp', markets: [{ id: 'BTC', base: 'btc', quote: 'usdc', multiplier: '1' }] }],
    assets: { btc: { symbol: 'BTC', name: 'Bitcoin' }, usdc: { symbol: 'USDC', name: 'USD Coin' } },
  }

  it('names an ID by its account, and a market by its pair and kind once listed', () => {
    expect(marketName('hl:perp:BTC', accounts)).toEqual({ venue: 'Hyperliquid', icon: 'hl.svg' })
    expect(marketName('hl:perp:BTC', accounts, { hl: listing })).toEqual({ venue: 'Hyperliquid', icon: 'hl.svg', pair: 'BTC/USDC', kind: 'perp' })
    expect(marketName('hl', accounts, { hl: listing })).toEqual({ venue: 'Hyperliquid', icon: 'hl.svg' })
    expect(marketName('hl:perp', accounts, { hl: listing })).toEqual({ venue: 'Hyperliquid', icon: 'hl.svg' })
  })

  it('leaves out what the catalogue lacks', () => {
    expect(marketName('hl:perp:DOGE', accounts, { hl: listing })).toEqual({ venue: 'Hyperliquid', icon: 'hl.svg' })
    expect(marketName('hl:spot:BTC', accounts, { hl: listing })).toEqual({ venue: 'Hyperliquid', icon: 'hl.svg' })
    expect(marketName('zzz:perp:BTC', accounts, { hl: listing })).toBeNull()
    expect(marketName('', accounts)).toBeNull()
  })
})
