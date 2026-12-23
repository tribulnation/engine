import { describe, expect, it } from 'vitest'
import { readPrice } from './sim'

describe('a price as read', () => {
  it('has its market\'s tick precision, with thousands grouped', () => {
    expect(readPrice('60586', '0.1')).toBe('60,586.0')
    expect(readPrice('114.93', '0.01')).toBe('114.93')
    expect(readPrice('2991.8', '1')).toBe('2,992')
  })

  it('keeps four significant digits below 1, where the tick would round the price away', () => {
    expect(readPrice('0.10543', '0.1')).toBe('0.1054')
    expect(readPrice('0.00012345', '0.01')).toBe('0.0001235')
    // Never fewer places than the tick has.
    expect(readPrice('0.5', '0.001')).toBe('0.500')
    expect(readPrice('0', '0.1')).toBe('0.0')
  })
})
