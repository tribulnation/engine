import { describe, expect, it } from 'vitest'
import type { FormField } from '$lib/types'
import { firstSentence, matching, parseDuration, parseText, parseTime, placeholderOf, showDuration, showTime, showValue, staticOptions } from './text'

const f: FormField = { key: 'x', title: 'X', type: 'string', enum: [], default: undefined, required: false }
const value = (field: Partial<FormField>, text: string) => {
  const r = parseText({ ...f, ...field }, text)
  return r.ok ? r.value : new Error(r.error)
}
const wrong = (field: Partial<FormField>, text: string) => {
  const r = parseText({ ...f, ...field }, text)
  return r.ok ? undefined : r.error
}

describe('a duration as text', () => {
  it('reads seconds, units and ISO, and sends ISO', () => {
    expect(parseDuration('90')).toBe('PT1M30S')
    expect(parseDuration('1h 30m')).toBe('PT1H30M')
    expect(parseDuration('250ms')).toBe('PT0.25S')
    expect(parseDuration('2d')).toBe('P2D')
    expect(parseDuration('PT10S')).toBe('PT10S')
    expect(parseDuration('0')).toBe('PT0S')
    expect(parseDuration('soon')).toBeNull()
    expect(parseDuration('P')).toBeNull()
  })

  it('shows what the engine has without rounding it, and reads it back as the same', () => {
    for (const iso of ['PT10S', 'PT1H30M', 'P2DT3H', 'PT0.25S', 'PT0S']) expect(parseDuration(showDuration(iso))).toBe(iso)
    expect(showDuration('PT1H30M')).toBe('1h 30m')
    expect(showDuration('every hour')).toBe('every hour')
  })
})

describe('a time as text', () => {
  it('reads a date and a time in the zone that is typed, and none when none is', () => {
    expect(parseTime('2026-12-24 15:00 UTC')).toBe('2026-12-24T15:00:00Z')
    // Without a zone it stays without one: the engine reads it as its process declares, not the form.
    expect(parseTime('2026-12-24 15:00')).toBe('2026-12-24T15:00:00')
    expect(parseTime('2026-12-24')).toBe('2026-12-24T00:00:00')
    // Another zone is kept as typed, not moved to UTC.
    expect(parseTime('2026-12-24T15:00:30+01:00')).toBe('2026-12-24T15:00:30+01:00')
    expect(parseTime('tomorrow')).toBeNull()
    expect(showTime('2026-12-24T15:00:00Z')).toBe('2026-12-24 15:00 UTC')
    expect(showTime('2026-12-24T15:00:30Z')).toBe('2026-12-24 15:00:30 UTC')
    expect(showTime('2026-12-24T15:00:00')).toBe('2026-12-24 15:00')
    // Fractions of a second are not lost on the way through the form.
    for (const iso of ['2026-12-24T15:00:30Z', '2026-12-24T15:00:30.250Z', '2026-12-24T15:00:00', '2026-12-24T15:00:30+01:00']) expect(parseTime(showTime(iso))).toBe(iso)
  })

  it('keeps a duration to the last digit, and one the form has no short text for as it is', () => {
    for (const iso of ['PT0.000001S', 'PT1H0.5S', 'P1DT0.1S']) expect(parseDuration(showDuration(iso))).toBe(iso)
    for (const odd of ['-PT1M30S', 'P1W', '00:05:00']) expect(showDuration(odd)).toBe(odd)
  })
})

describe('markets as text', () => {
  it('takes a list of market specs as markets between commas, each with its multiplier', () => {
    const specs = { type: 'array' as const, item: 'market-spec' as const }
    expect(value(specs, 'hl:perp:BTC, kraken:perp:BTC x1000')).toEqual([{ market: 'hl:perp:BTC' }, { market: 'kraken:perp:BTC', multiplier: '1000' }])
    expect(showValue({ ...f, ...specs }, [{ market: 'hl:perp:BTC' }, { market: 'kraken:perp:BTC', multiplier: '1000' }])).toBe('hl:perp:BTC, kraken:perp:BTC x1000')
    expect(wrong(specs, 'hl:perp:BTC, sol')).toContain('account:exchange:market')
  })

  it('refuses a market that is no market id before the engine is asked', () => {
    expect(value({ type: 'market' }, 'hl:perp:SOL')).toBe('hl:perp:SOL')
    expect(wrong({ type: 'market' }, 'sol')).toBe('account:exchange:market')
  })
})

describe('what a text means for a field', () => {
  it('is nothing when empty, whatever the type', () => {
    for (const type of ['string', 'number', 'boolean', 'enum', 'object'] as const) expect(value({ type }, '  ')).toBeUndefined()
  })

  it('takes a number as a number, a decimal as the digits typed, and says what is neither', () => {
    expect(value({ type: 'number' }, '0.50')).toBe(0.5)
    expect(value({ type: 'number', decimal: true }, '0.0030')).toBe('0.0030')
    expect(value({ type: 'integer' }, '25')).toBe(25)
    expect(wrong({ type: 'integer' }, '2.5')).toBe('a whole number')
    expect(wrong({ type: 'number' }, '-')).toBe('a number, like 1000 or 0.5')
    expect(wrong({ type: 'number', decimal: true }, 'abc')).toBe('a number, like 1000 or 0.5')
  })

  it('takes true and false in the words people type', () => {
    expect(value({ type: 'boolean' }, 'yes')).toBe(true)
    expect(value({ type: 'boolean' }, 'F')).toBe(false)
    expect(wrong({ type: 'boolean' }, 'maybe')).toBe('true or false')
  })

  it('sends an enum as text, numbers too, from what starts one of its values only', () => {
    const mode = { type: 'enum' as const, enum: ['cancel_place', 'replace'] }
    expect(value(mode, 'replace')).toBe('replace')
    expect(value(mode, 'R')).toBe('replace')
    expect(wrong(mode, 'x')).toBe('one of cancel_place, replace')
    // An enum of numbers is sent as text, as the control it replaced did.
    expect(value({ type: 'enum', enum: [1, 2, 3] }, '1')).toBe('1')
    expect(wrong({ type: 'enum', enum: ['buy', 'both', 'sell'] }, 'b')).toBe('one of buy, both, sell')
  })

  it('reads a market with its multiplier, and a list of ids', () => {
    expect(value({ type: 'market-spec' }, 'hl:perp:kPEPE x1000')).toEqual({ market: 'hl:perp:kPEPE', multiplier: '1000' })
    expect(value({ type: 'market-spec' }, 'hl::BNB')).toEqual({ market: 'hl::BNB' })
    expect(value({ type: 'array', item: 'market' }, 'hl::BTC, hl::ETH')).toEqual(['hl::BTC', 'hl::ETH'])
  })

  it('reads JSON, a list also as words with commas, and refuses what does not parse', () => {
    expect(value({ type: 'object', json: true }, '{"a": 1}')).toEqual({ a: 1 })
    expect(wrong({ type: 'object', json: true }, '{"a": ')).toBe('not valid JSON')
    expect(wrong({ type: 'object', json: true }, '[1]')).toBe('an object, like {"key": "value"}')
    expect(value({ type: 'array', json: true }, 'a, b, 3')).toEqual(['a', 'b', 3])
    expect(value({ type: 'array', json: true }, '["a", "b"]')).toEqual(['a', 'b'])
    expect(wrong({ type: 'array', json: true }, '["a", ')).toBe('not valid JSON')
  })

  it('keeps plain text as typed', () => {
    expect(value({ type: 'string' }, 'two  words ')).toBe('two  words ')
    expect(value({ type: 'market' }, ' hl::BTC ')).toBe('hl::BTC')
  })
})

describe('a value as text', () => {
  it('reads back as the same value', () => {
    const cases: [Partial<FormField>, unknown][] = [
      [{ type: 'number' }, 0.5], [{ type: 'number', decimal: true }, '0.0030'], [{ type: 'boolean' }, false],
      [{ type: 'string', hint: 'duration' }, 'PT1H30M'], [{ type: 'string', hint: 'date-time' }, '2026-12-24T15:00:00Z'],
      [{ type: 'market-spec' }, { market: 'hl:perp:kPEPE', multiplier: '1000' }], [{ type: 'array', item: 'market' }, ['hl::BTC', 'hl::ETH']],
      [{ type: 'object', json: true }, { a: { b: [1, 2] } }], [{ type: 'array', json: true }, ['a', 'b']], [{ type: 'array', json: true }, ['a, b', '1']],
    ]
    for (const [field, v] of cases) expect(value(field, showValue({ ...f, ...field }, v))).toEqual(v)
  })

  it('shows nothing for none, and a list of plain values without brackets', () => {
    expect(showValue(f, null)).toBe('')
    expect(showValue({ ...f, type: 'array', json: true }, ['a', 'b'])).toBe('a, b')
    expect(showValue({ ...f, type: 'object', json: true }, { a: 1 })).toBe('{ "a": 1 }')
  })
})

describe('an empty cell', () => {
  it('says in grey what it stands for: its default, what a blank means, required or none', () => {
    expect(placeholderOf({ ...f, type: 'number', default: '1' })).toBe('1')
    expect(placeholderOf({ ...f, hint: 'duration', default: 'PT10S' })).toBe('10s')
    expect(placeholderOf({ ...f, type: 'boolean', default: false })).toBe('false')
    expect(placeholderOf({ ...f, required: true })).toBe('required')
    expect(placeholderOf({ ...f, type: 'number', default: null, description: 'Largest long (None: unlimited)' })).toBe('unlimited')
    expect(placeholderOf({ ...f, type: 'number', default: null })).toBe('none')
    expect(placeholderOf({ ...f, type: 'object', json: true, default: {} })).toBe('none')
  })

  it('offers an enum\'s values and true or false, the default marked', () => {
    expect(staticOptions({ ...f, type: 'enum', enum: ['buy', 'sell'], default: 'sell' })).toEqual([{ value: 'buy', note: undefined }, { value: 'sell', note: 'default' }])
    expect(staticOptions({ ...f, type: 'boolean', default: true })?.map(o => o.value)).toEqual(['true', 'false'])
    expect(staticOptions(f)).toBeNull()
  })
})

describe('choices as one types', () => {
  it('keeps those every word is in, the ones that start with the text first', () => {
    const all = [{ value: 'kraken:perp:ETH', note: 'ETH/USD perp' }, { value: 'hl:perp:ETH', note: 'ETH/USDC perp' }, { value: 'hl:perp:BTC' }]
    expect(matching(all, 'eth').map(o => o.value)).toEqual(['kraken:perp:ETH', 'hl:perp:ETH'])
    expect(matching(all, 'hl').map(o => o.value)).toEqual(['hl:perp:ETH', 'hl:perp:BTC'])
    expect(matching(all, 'usdc eth').map(o => o.value)).toEqual(['hl:perp:ETH'])
    expect(matching(all, '')).toBe(all)
  })

  it('takes the first sentence of a description', () => {
    expect(firstSentence('Hedge the fills of the listed markets. More words follow.')).toBe('Hedge the fills of the listed markets.')
    expect(firstSentence('Costs 0.5 bps at most\nmore')).toBe('Costs 0.5 bps at most')
    expect(firstSentence(null)).toBe('')
  })
})

describe('what an empty cell reads, typed in', () => {
  it('is the empty cell, not text to send', () => {
    // "none" is what the cell shows when it holds nothing: typed, it holds nothing.
    expect(value({}, 'none')).toBeUndefined()
    expect(value({ type: 'number' }, 'None')).toBeUndefined()
    // A field with a default reads its default when empty: "none" there is text like any other.
    expect(value({ default: 'abc' }, 'none')).toBe('none')
    expect(value({ required: true }, 'none')).toBe('none')
  })

  it('refuses a number the engine cannot hold instead of sending nothing', () => {
    expect(wrong({ type: 'number' }, '1e400')).toBe('too large a number')
    expect(value({ type: 'number' }, '1e300')).toBe(1e300)
    // A decimal goes as its digits.
    expect(value({ type: 'string', decimal: true }, '1e400')).toBe('1e400')
  })
})
