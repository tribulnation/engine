import { describe, expect, it } from 'vitest'
import type { CheckData, ChecksConfigData, MarketData } from '$lib/sim'
import { finding, findings, groupNets, listed, signed, verdict } from './checks'

const config: ChecksConfigData = {
  groups: {
    BTC: { markets: { 'hl:perp:BTC': '1', 'kraken:perp:BTC': '1' }, target: '0', tolerance: '0.001' },
    ETH: { markets: { 'hl:perp:ETH': '1', 'kraken:perp:ETH': '0.50' }, target: '0', tolerance: '0.001' },
  },
  limits: {}, settle_within: 5, track_within: 3, interval: 1,
}
const market = (id: string, position: string) => ({ id, position }) as MarketData
const MARKETS = ['hl:perp:BTC', 'kraken:perp:BTC', 'hl:perp:ETH', 'kraken:perp:ETH']
const check = (over: Partial<CheckData>): CheckData => ({
  name: 'exposure_settles', label: 'Net exposure settles within 5 s', detail: '', status: 'fail', violations: [], count: 0,
  first_failed_at: null, checked_at: 20, ...over,
})

describe('sim checks', () => {
  it('reads what a violation is about: a group, a market (whose id has colons) or a task', () => {
    expect(finding('ETH: net off target for 180.78s from t+4.43s (allowed 5.0s)', config, MARKETS))
      .toEqual({ subject: { kind: 'group', name: 'ETH' }, text: 'net off target for 180.78s from t+4.43s (allowed 5.0s)' })
    expect(finding('hl:perp:BTC: order 7 traded 0.1 at 60000 against own order 3', config, MARKETS).subject).toEqual({ kind: 'market', name: 'hl:perp:BTC' })
    expect(finding('quote/btc: position 0.2, venue 0.1 for 4.0 s from t+12.00s', config, MARKETS).subject).toEqual({ kind: 'task', name: 'quote/btc' })
    expect(finding('something else', config, MARKETS)).toEqual({ subject: { kind: 'other', name: '' }, text: 'something else' })
  })

  it('lists a check’s violations newest first and names whom it fails for once each', () => {
    const all = findings(check({ violations: ['ETH: a', 'BTC: b', 'ETH: c'] }), config, MARKETS)
    expect(all.map(f => f.text)).toEqual(['c', 'b', 'a'])
    expect(listed(['a', 'b', 'c'])).toBe('a, b and c')
    expect(listed([])).toBe('')
  })

  it('nets each group over the venue’s positions now, by its multipliers, and says whether that is off target', () => {
    const nets = groupNets(config, [market('hl:perp:BTC', '1.904'), market('kraken:perp:BTC', '-1.9035'), market('hl:perp:ETH', '0.3'), market('kraken:perp:ETH', '-0.2')])
    expect(nets.map(g => [g.name, g.net, g.off])).toEqual([['BTC', '0.0005', false], ['ETH', '0.2', true]])
    expect(nets[1].legs).toEqual([{ market: 'hl:perp:ETH', multiplier: '1', position: '0.3' }, { market: 'kraken:perp:ETH', multiplier: '0.5', position: '-0.2' }])
    expect(nets[0].target + ' ± ' + nets[0].tolerance).toBe('0 ± 0.001')
  })

  it('does not guess a net when the venue lacks one of the group’s markets', () => {
    const [btc] = groupNets(config, [market('hl:perp:BTC', '1')])
    expect([btc.net, btc.off, btc.legs[1].position]).toEqual([null, false, null])
  })

  it('writes signed quantities', () => {
    expect(['1.9040', '-0.50', '0.000', null].map(signed)).toEqual(['+1.904', '−0.5', '0', '–'])
  })

  it('splits the checks by outcome', () => {
    const v = verdict({ since: 0, config, checks: [check({}), check({ name: 'no_overshoot', status: 'pass' }), check({ name: 'within_limits', status: 'off' })] })
    expect([v.failing.length, v.passing.length, v.off.length]).toEqual([1, 1, 1])
    expect(verdict(null).failing).toEqual([])
  })
})
