import { describe, expect, it } from 'vitest'
import type { EventData } from '$lib/sim'
import { eventKind, eventText, matchingEvents, withOlderEvents } from './events'

const base = (seq: number) => ({ seq, at: seq / 10, ts: '2026-12-22T15:25:40Z' })
const fill = (seq: number, market: string, maker: boolean): EventData => ({
  ...base(seq), type: 'fill', trade_id: `t${seq}`, account: market.split(':')[0], market, order_id: `o${seq}`, client_id: null,
  side: 1, qty: '0.0080', price: '60679.10', maker, fee: '0.1', counterparty: null, position: '1.9120',
})
const placed = (seq: number, market: string): EventData => ({
  ...base(seq), type: 'placed', account: market.split(':')[0], market, order_id: `hl-${seq}`, client_id: null, side: -1,
  price: '116.9', qty: '2.138', order_type: 'POST_ONLY', ioc: false,
})
const fault = (seq: number): EventData => ({ ...base(seq), type: 'fault', kind: 'read_lag', account: 'hl', market: null, method: 'open_orders' })
const control = (seq: number): EventData => ({ ...base(seq), type: 'control', action: 'move_mid', target: 'BTC', detail: '-1%', actor: 'ui' })

const LOG = [placed(1, 'hl:perp:SOL'), fill(2, 'hl:perp:BTC', false), fault(3), control(4), fill(5, 'kraken:perp:BTC', true)]

describe('sim events', () => {
  it('says what happened without repeating the market', () => {
    expect(LOG.map(eventText)).toEqual([
      'sell 2.138 @ 116.9 post only · order hl-1',
      'buy 0.008 @ 60679.1 · position 1.912',
      'read lag on open_orders of hl',
      'ui: move mid BTC, -1%',
      'buy 0.008 @ 60679.1 · position 1.912',
    ])
  })

  it('tags routine order flow quietly and what went wrong loudly', () => {
    expect(LOG.map(e => eventKind(e).tone)).toEqual(['quiet', 'info', 'warn', 'info', 'good'])
    expect(eventKind(LOG[4]).word).toBe('maker fill')
  })

  it('filters by kind, by market and by every word, newest first', () => {
    const seqs = (f: Parameters<typeof matchingEvents>[1]) => matchingEvents(LOG, f).map(e => e.seq)
    expect(seqs({ group: '', market: '', q: '' })).toEqual([5, 4, 3, 2, 1])
    expect(seqs({ group: 'fills', market: '', q: '' })).toEqual([5, 2])
    expect(seqs({ group: 'fills', market: 'hl:perp:BTC', q: '' })).toEqual([2])
    expect(seqs({ group: '', market: 'hl:perp:BTC', q: '' })).toEqual([2])
    expect(seqs({ group: '', market: '', q: 'maker BTC' })).toEqual([5])
    expect(seqs({ group: 'controls', market: '', q: 'nothing' })).toEqual([])
  })

  it('puts older events in front of what the feed keeps, each once', () => {
    expect(withOlderEvents([placed(0, 'hl:perp:SOL'), LOG[0], LOG[1]], LOG.slice(1)).map(e => e.seq)).toEqual([0, 1, 2, 3, 4, 5])
    expect(withOlderEvents([], LOG)).toEqual(LOG)
  })
})
