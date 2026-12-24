import { describe, expect, it } from 'vitest'
import { exchangeLabel, type MarketExchange } from './markets'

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
