import { describe, expect, it } from 'vitest'
import { activityRows } from '$lib/activity'
import type { AuditEntry, ControlAction, TaskAuditEntry } from '$lib/types'
import { arrivals, byDay, search, withOlder } from './rows'

const taskEntry = (over: Partial<TaskAuditEntry>): TaskAuditEntry => ({
  ts: '2026-12-21T17:20:12Z', process: 'spread-watch', id: 'eth-kraken', action: 'stop', actor: 'cli', door: null,
  params: null, outcome: 'done', error: null, ...over,
})
const stackEntry = (over: Partial<AuditEntry>): AuditEntry => ({
  stack: 'btc-quote', ts: '2026-12-21T17:20:02Z', actor: 'ana', action: 'apply', plan: null, result: null, note: null, ...over,
})
const auto: ControlAction = { action: 'auto-start', key: 'mid/btc', actor: 'quote/btc', cause: null, ts: '2026-12-21T17:21:00Z' }

const STORED = [
  taskEntry({}),
  taskEntry({ ts: '2026-12-21T17:20:30Z', action: 'start', actor: 'ui', door: 'ana', outcome: 'refused', error: 'mid/btc is not running' }),
  stackEntry({}),
  stackEntry({ ts: '2026-12-21T17:20:05Z', stack: 'btc-recorders', action: 'pause' }),
  stackEntry({ ts: '2026-12-21T17:20:12.5Z', stack: 'eth-watchers', actor: 'cli', action: 'detach', note: 'spread-watch/eth-kraken stopped by cli' }),
]
const rows = activityRows(STORED, [auto])
const line = (r: { actor: string, verb: string, name: string }) => `${r.actor} ${r.verb} ${r.name}`

describe('the activity rows', () => {
  it('searches who, what, the name and the outcome, for every word', () => {
    expect(search(rows, '')).toBe(rows)
    expect(search(rows, 'cli').map(line)).toEqual(['cli detached eth-watchers', 'cli stopped spread-watch/eth-kraken'])
    expect(search(rows, 'started').map(line)).toEqual(['engine started mid/btc', 'ui via ana started spread-watch/eth-kraken'])
    expect(search(rows, 'ETH-KRAKEN  refused').map(line)).toEqual(['ui via ana started spread-watch/eth-kraken'])
    expect(search(rows, 'ana recorders stopped')).toEqual([])
  })

  it('puts each row under its day, today and yesterday by name', () => {
    // Local times: a day is the reader's day.
    const at = (ts: string) => taskEntry({ ts, action: 'restart' })
    const old = activityRows([at('2026-12-21T17:20:12'), at('2026-12-21T08:00:00'), at('2026-12-20T09:00:00'), at('2026-12-14T09:00:00')])
    const days = byDay(old, new Date('2026-12-21T23:00:00'))
    expect(days.map(d => [d.day, d.rows.length])).toEqual([['Today', 2], ['Yesterday', 1], ['Mon, Dec 14', 1]])
  })

  it('adds older entries once each', () => {
    const older = [...STORED, taskEntry({ ts: '2026-12-20T09:00:00Z', action: 'restart' })]
    expect(withOlder(STORED.slice(0, 3), older).length).toBe(6)
    expect(withOlder(STORED, STORED)).toEqual(STORED)
  })

  it('tells the rows that arrived since the list was shown', () => {
    const later = activityRows([taskEntry({ ts: '2026-12-21T17:25:00Z', action: 'restart', actor: 'ui' }), ...STORED], [auto])
    expect(arrivals(rows, later).map(line)).toEqual(['ui restarted spread-watch/eth-kraken'])
    expect(arrivals(rows, rows)).toEqual([])
  })
})
