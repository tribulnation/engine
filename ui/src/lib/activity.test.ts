import { describe, expect, it } from 'vitest'
import { activityRows, resultSummary } from './activity'
import type { AuditEntry, ControlAction, TaskAuditEntry } from './types'

const taskEntry = (over: Partial<TaskAuditEntry>): TaskAuditEntry => ({
  ts: '2026-12-21T17:20:12Z', process: 'spread-watch', id: 'eth-kraken', action: 'stop', actor: 'cli', door: null,
  params: null, outcome: 'done', error: null, ...over,
})
const stackEntry = (over: Partial<AuditEntry>): AuditEntry => ({
  stack: 'btc-quote', ts: '2026-12-21T17:20:02Z', actor: 'ana', action: 'apply', plan: null, result: null, note: null, ...over,
})
const control = (over: Partial<ControlAction>): ControlAction => ({
  action: 'start', key: 'mid/btc', actor: 'ui', cause: null, ts: '2026-12-21T17:21:00Z', ...over,
})
const line = (r: { actor: string, verb: string, name: string, note: string }) => `${r.actor} ${r.verb} ${r.name}${r.note ? ` · ${r.note}` : ''}`

describe('activity rows', () => {
  it('puts stored task and stack entries in one list, newest first', () => {
    const rows = activityRows([
      stackEntry({ result: { ok: true, reason: null, steps: [{ key: 'mid/btc', action: 'create', outcome: 'done', error: null }, { key: 'quote/btc', action: 'create', outcome: 'done', error: null }] } }),
      taskEntry({}),
      stackEntry({ stack: 'eth-watchers', ts: '2026-12-21T17:20:12.500Z', actor: 'cli', action: 'detach', note: 'spread-watch/eth-kraken stopped by cli' }),
    ])
    expect(rows.map(line)).toEqual([
      'cli detached eth-watchers · spread-watch/eth-kraken stopped by cli',
      'cli stopped spread-watch/eth-kraken',
      'ana applied btc-quote · started 2 tasks',
    ])
    expect(rows.map(r => [r.kind, r.tone])).toEqual([['stack', 'warn'], ['task', 'quiet'], ['stack', 'quiet']])
  })

  it('says what was refused, what never ended, a delete, and who came through a front door', () => {
    const rows = activityRows([
      taskEntry({ action: 'start', outcome: 'refused', error: "No process named 'nope'.", actor: 'ui', door: 'ana@desk' }),
      taskEntry({ ts: '2026-12-21T17:20:11Z', action: 'restart', outcome: 'pending' }),
      taskEntry({ ts: '2026-12-21T17:20:10Z', params: { purge: true } }),
    ])
    expect(rows.map(line)).toEqual([
      "ui via ana@desk started spread-watch/eth-kraken · refused: No process named 'nope'.",
      'cli restarted spread-watch/eth-kraken · no outcome recorded',
      'cli deleted spread-watch/eth-kraken',
    ])
    expect(rows[0].tone).toBe('bad')
  })

  it('sums up an apply in the past tense, and a failed one by its reason', () => {
    const step = (action: 'create' | 'restart' | 'stop' | 'unchanged', outcome: 'done' | 'failed' | 'skipped' = 'done') => ({ key: 'a/b', action, outcome, error: null })
    expect(resultSummary({ ok: true, reason: null, steps: [step('stop'), step('restart'), step('create'), step('create'), step('unchanged')] })).toBe('stopped 1 task, restarted 1, started 2')
    expect(resultSummary({ ok: true, reason: null, steps: [step('unchanged')] })).toBe('nothing to change')
    expect(resultSummary({ ok: false, reason: 'mid/btc did not become ready', steps: [step('create', 'failed')] })).toBe('failed: mid/btc did not become ready')
    const row = activityRows([stackEntry({ action: 'reapply', actor: 'engine', result: { ok: true, reason: null, steps: [step('create')] } })])[0]
    expect(line(row)).toBe('engine applied btc-quote · on its start: started 1 task')
  })

  it('calls a stack taken away without a task stopped released, and one whose tasks were stopped removed', () => {
    const step = (action: 'stop' | 'unchanged') => ({ key: 'a/b', action, outcome: 'done' as const, error: null })
    const rows = activityRows([
      stackEntry({ ts: '2026-12-21T17:00:00Z', action: 'delete', actor: 'ui', result: { ok: true, reason: null, steps: [] } }),
      stackEntry({ ts: '2026-12-21T17:01:00Z', stack: 'sol-pair', action: 'delete', actor: 'ui', result: { ok: true, reason: null, steps: [step('stop'), step('stop')] } }),
    ])
    expect(rows.map(line)).toEqual(['ui removed sol-pair · stopped 2 tasks', 'ui released btc-quote'])
  })

  it('tells "Apply again" from the resume of a pause, which the engine stores as the same action', () => {
    const rows = activityRows([
      stackEntry({ ts: '2026-12-21T17:00:00Z' }),
      stackEntry({ ts: '2026-12-21T17:01:00Z', action: 'pause' }),
      stackEntry({ ts: '2026-12-21T17:02:00Z', action: 'resume' }),
      stackEntry({ ts: '2026-12-21T17:03:00Z', action: 'detach', actor: 'cli' }),
      stackEntry({ ts: '2026-12-21T17:04:00Z', action: 'resume' }),
      // Its predecessor is past the end of the list: the stored word stays.
      stackEntry({ stack: 'sol-pair', ts: '2026-12-21T17:05:00Z', action: 'resume' }),
    ])
    expect(rows.map(r => `${r.verb} ${r.name}`)).toEqual([
      'resumed sol-pair', 'applied again btc-quote', 'detached btc-quote', 'resumed btc-quote', 'paused btc-quote', 'applied btc-quote',
    ])
  })

  it('adds from the live feed only what nothing stores: what the engine did on its own', () => {
    const rows = activityRows([taskEntry({})], [
      control({ action: 'stop', key: 'spread-watch/eth-kraken', actor: 'cli', ts: '2026-12-21T17:20:12.100Z' }),
      control({ action: 'start', actor: 'stack:btc-quote by ana' }),
      control({ action: 'auto-start', key: 'mid/eth', actor: 'quote/eth', ts: '2026-12-21T17:22:00Z' }),
      control({ action: 'stop', key: 'quote/eth', actor: 'cli', cause: 'mid/eth', ts: '2026-12-21T17:23:00Z' }),
      control({ action: 'auto-stop', key: 'mid/eth', actor: 'runtime', ts: '2026-12-21T17:24:00Z' }),
    ])
    expect(rows.map(line)).toEqual([
      'engine stopped mid/eth · nothing requires it any more',
      'engine stopped quote/eth · because mid/eth stopped',
      'engine started mid/eth · quote/eth requires it',
      'cli stopped spread-watch/eth-kraken',
    ])
  })

  it('shows, for one task, what a stack entry did to it and only its own actions from the feed', () => {
    const steps = [
      { key: 'mid/btc', action: 'restart' as const, outcome: 'done' as const, error: null },
      { key: 'quote/btc', action: 'unchanged' as const, outcome: 'done' as const, error: null },
    ]
    const stored = [
      stackEntry({ result: { ok: true, reason: null, steps } }),
      stackEntry({ ts: '2026-12-21T17:10:00Z', action: 'detach', actor: 'cli', note: 'quote/btc stopped by cli' }),
      taskEntry({ process: 'mid', id: 'btc', ts: '2026-12-21T17:00:00Z', action: 'start' }),
    ]
    const live = [control({ action: 'auto-start', actor: 'quote/btc' }), control({ action: 'auto-start', key: 'mid/eth', actor: 'quote/eth' })]
    expect(activityRows(stored, live, 'mid/btc').map(line)).toEqual([
      'engine started mid/btc · quote/btc requires it',
      'ana restarted mid/btc · with stack btc-quote',
      'cli started mid/btc',
    ])
    expect(activityRows(stored.slice(0, 2), live, 'quote/btc')).toEqual([])
  })

  it('gives every row its own id, also two of one instant', () => {
    const ids = activityRows([taskEntry({}), taskEntry({})]).map(r => r.id)
    expect(new Set(ids).size).toBe(2)
  })
})
