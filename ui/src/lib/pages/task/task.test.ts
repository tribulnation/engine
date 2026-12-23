import { describe, expect, it } from 'vitest'
import type { Attempt, LogEntry, Process, RestartPolicy } from '$lib/types'
import { failedAfter, hasOlder, paramRows, runs, valueText } from './task'

const restart: RestartPolicy = { on: 'error', delay: 2, max_attempts: 3, limit: null, backoff: 1, max_delay: null, reset_after: 60 }
const schema = {
  type: 'object',
  required: ['market'],
  properties: {
    market: { type: 'string', title: 'Market' },
    every: { type: 'number', default: 0.25, title: 'Every' },
    depth: { type: 'integer', default: 10, title: 'Depth' },
  },
}
const proc = { schema, restart } as unknown as Process

describe('a failed task', () => {
  it('says how many of its tries it used', () => {
    expect(failedAfter({ attempt: 3 }, proc)).toBe('after 3 of 3 tries')
    expect(failedAfter({ attempt: 5 }, proc)).toBe('after 3 of 3 tries')
    expect(failedAfter({ attempt: 2 }, { restart: { ...restart, max_attempts: null } })).toBe('after 2 tries')
    // One try: "failed" says it all.
    expect(failedAfter({ attempt: 1 }, { restart: { ...restart, on: 'never' } })).toBe('')
    expect(failedAfter({ attempt: 1 })).toBe('')
  })
})

describe('params as stored', () => {
  it('shows a value as the engine holds it', () => {
    expect(valueText('hl:perp:BTC')).toBe('hl:perp:BTC')
    expect(valueText(0.25)).toBe('0.25')
    expect(valueText(false)).toBe('false')
    expect(valueText([{ a: 1 }])).toBe('[{"a":1}]')
    expect(valueText(null)).toBe('none')
  })

  it('lists what is set in the schema\'s order, then what the schema does not have, then the defaults', () => {
    const rows = paramRows({ params: { legacy: 'x', every: 0.5, market: 'hl:perp:BTC' } }, proc)
    expect(rows).toEqual([
      { key: 'market', text: 'hl:perp:BTC', isDefault: false },
      { key: 'every', text: '0.5', isDefault: false },
      { key: 'legacy', text: 'x', isDefault: false },
      { key: 'depth', text: '10', isDefault: true },
    ])
  })

  it('lists the params of a task whose process is gone under their own keys', () => {
    expect(paramRows({ params: { b: 2, a: 1 } }, null).map(r => r.key)).toEqual(['b', 'a'])
    expect(paramRows({ params: {} }, null)).toEqual([])
  })
})

describe('a log as runs', () => {
  const line = (id: number, start: number | null, attempt: number | null): LogEntry =>
    ({ id, ts: `2026-12-21T17:20:${String(id).padStart(2, '0')}Z`, start, attempt, level: 'INFO', logger: 'x', msg: `line ${id}` })
  const attempt = (start: number, n: number, more: Partial<Attempt> = {}): Attempt =>
    ({ start, attempt: n, started_at: '2026-12-21T17:20:00Z', ended_at: null, error: null, traceback: null, log_count: 2, ...more })

  it('puts the newest run first and each run\'s newest line first, counting runs across starts', () => {
    const got = runs([line(1, 1, 0), line(2, 1, 1), line(3, 1, 2), line(4, 2, 1), line(5, 2, 1)], [attempt(2, 1), attempt(1, 2), attempt(1, 1)])
    expect(got.map(r => [r.id, r.n, r.rows.map(e => e.id)])).toEqual([['2.1', 3, [5, 4]], ['1.2', 2, [3]], ['1.1', 1, [2, 1]]])
    expect(got[0].info?.start).toBe(2)
  })

  it('keeps a run on record whose lines are not loaded, and one the record does not have yet', () => {
    const got = runs([line(9, 1, 3)], [attempt(1, 1), attempt(1, 2)])
    expect(got.map(r => [r.id, r.rows.length, r.info !== null])).toEqual([['1.3', 1, false], ['1.2', 0, true], ['1.1', 0, true]])
    expect(runs([], [])).toEqual([])
  })

  it('takes a line stored before runs were numbered as of the first', () => {
    expect(runs([line(1, null, null)], []).map(r => r.id)).toEqual(['1.1'])
  })

  it('knows when the engine holds more lines of a run than are loaded', () => {
    const [one] = runs([line(1, 1, 0), line(2, 1, 1)], [attempt(1, 1, { log_count: 2 })])
    // The line written before the first attempt is not in the record's count.
    expect(hasOlder(one)).toBe(true)
    const [whole] = runs([line(2, 1, 1), line(3, 1, 1)], [attempt(1, 1, { log_count: 2 })])
    expect(hasOlder(whole)).toBe(false)
    expect(hasOlder(runs([line(2, 1, 1)], [])[0])).toBe(false)
  })
})
