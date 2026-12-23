// The sim's event log as the Events tab shows it: what each event says, the filters, and which rows are on screen.

import { dec, sideWord } from '$lib/sim'
import type { EventData, EventType } from '$lib/sim'
import type { Tone } from '$lib/derive'

/** A filter of the log: the event types that answer one question. */
export type EventGroup = {
  id: string
  label: string
  types: EventType[]
}

export const EVENT_GROUPS: EventGroup[] = [
  { id: 'fills', label: 'Fills', types: ['fill'] },
  { id: 'orders', label: 'Orders', types: ['placed', 'cancelled'] },
  { id: 'rejects', label: 'Rejects', types: ['rejected'] },
  { id: 'violations', label: 'Violations', types: ['self_trade', 'rule_violation'] },
  { id: 'faults', label: 'Faults', types: ['fault'] },
  { id: 'controls', label: 'Controls', types: ['control', 'kill'] },
]

const NAME: Record<EventType, string> = {
  placed: 'placed', cancelled: 'cancelled', rejected: 'rejected', fill: 'fill', self_trade: 'self-trade',
  rule_violation: 'rule broken', fault: 'fault', kill: 'kill', control: 'control',
}

/** The event's kind in a word or two, and the tone of its tag: routine order flow is quiet. */
export function eventKind(e: EventData): { word: string, tone: Tone } {
  const tone: Tone = e.type === 'fill' ? (e.maker ? 'good' : 'info')
    : e.type === 'rejected' || e.type === 'fault' ? 'warn'
    : e.type === 'self_trade' || e.type === 'rule_violation' || e.type === 'kill' ? 'bad'
    : e.type === 'control' ? 'info' : 'quiet'
  return { word: e.type === 'fill' ? (e.maker ? 'maker fill' : 'taker fill') : NAME[e.type], tone }
}

/** The market an event is about, if any; a fault on a whole account has none. */
export function eventMarket(e: EventData): string | null {
  return 'market' in e ? e.market : null
}

/** What happened, without the time, the kind and the market, which have their own columns. */
export function eventText(e: EventData): string {
  switch (e.type) {
    case 'placed':
      return `${sideWord(e.side)} ${dec(e.qty)} @ ${dec(e.price)} ${e.order_type.toLowerCase().replace('_', ' ')}${e.ioc ? ' ioc' : ''} · order ${e.order_id}`
    case 'cancelled':
      return `order ${e.order_id}, ${dec(e.remaining)} left`
    case 'rejected':
      return `${e.client_id ? `${e.client_id}: ` : ''}${e.reason}`
    case 'fill':
      return `${sideWord(e.side)} ${dec(e.qty)} @ ${dec(e.price)}${e.counterparty ? ` against ${e.counterparty}` : ''} · position ${dec(e.position)}`
    case 'self_trade':
      return `${dec(e.qty)} @ ${dec(e.price)}: order ${e.taker_order} hit the account’s own order ${e.maker_order}`
    case 'rule_violation':
      return `${e.client_id ? `${e.client_id}: ` : ''}${e.rule}`
    case 'fault':
      return `${e.kind.replace('_', ' ')} on ${e.method}${e.market ? '' : ` of ${e.account}`}`
    case 'kill':
      return `${e.actor} killed ${e.task}, ${e.restart ? 'restarting' : 'it stays down'}`
    case 'control':
      if (e.action === 'apply') return `${e.actor} applied new code: ${e.detail.replace(/^apply: /, '')}`
      return `${e.actor}: ${e.action.replace('_', ' ')}${e.target ? ` ${e.target}` : ''}${e.detail ? `, ${e.detail}` : ''}`
  }
}

export type EventFilter = {
  /** An `EVENT_GROUPS` id; empty for every type */
  group: string
  /** A market id; empty for all */
  market: string
  /** Words that must all be in the row */
  q: string
}

/** The events the filters leave, newest first. The search looks at the kind, the market and what happened. */
export function matchingEvents(all: readonly EventData[], { group, market, q }: EventFilter): EventData[] {
  const types = EVENT_GROUPS.find(g => g.id === group)?.types
  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  const out: EventData[] = []
  for (let i = all.length - 1; i >= 0; i--) {
    const e = all[i]
    if (types && !types.includes(e.type)) continue
    if (market && eventMarket(e) !== market) continue
    if (words.length) {
      const line = `${eventKind(e).word} ${eventMarket(e) ?? ''} ${eventText(e)}`.toLowerCase()
      if (!words.every(w => line.includes(w))) continue
    }
    out.push(e)
  }
  return out
}

/** Events fetched from further back, in front of what the feed keeps; both oldest first. */
export function withOlderEvents(older: readonly EventData[], kept: readonly EventData[]): EventData[] {
  if (!older.length) return [...kept]
  const first = kept[0]?.seq ?? Infinity
  return [...older.filter(e => e.seq < first), ...kept]
}
