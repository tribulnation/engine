import { describe, expect, it } from 'vitest'
import { AUDIT_LIMIT } from './api'
import type { Drift, Process, StackState, StackStatus, StoredAction, Task, TaskStatus } from './types'
import { ago, connection, failing, shortReason, since, stackMark, stackStatus, stackWhy, stopWords, taskMark, taskStatus, tries } from './derive'

// The simulator's state the redesign was drawn on: two funding collectors failed for good (one of them in a stack),
// a stack detached by a hand stop, one paused on purpose, the rest as declared.
const ERROR = 'RuntimeError: funding history for kraken:perp:DOGE is incomplete: the venue returned 2 of 8 settlements (HTTP 502 from /v1/private/funding-history, request id 7f3c1e0a)'

function task(key: string, status: TaskStatus = 'running', more: Partial<Task> = {}): Task {
  const [process, id] = key.split('/')
  return {
    process, id, key, status, params: {}, attempt: 1, start: 1, stop_reason: null, error: null, traceback: null,
    started_at: '2026-12-21T17:20:00Z', stopped_at: null, ...more,
  }
}

function stack(name: string, status: StackStatus, keys: string[], more: Partial<StackState> = {}): StackState {
  const tasks = keys.map(key => ({ process: key.split('/')[0], id: key.split('/')[1], params: {} }))
  return {
    spec: { name, tasks, kind: null, params: null, owner: 'ops', labels: {}, description: null },
    status, reason: null, drift: [], live: [], updated_at: '2026-12-21T17:20:30Z', applied_at: '2026-12-21T17:20:00Z', applied_by: 'ana',
    ...more,
  }
}

const drift = (key: string, kind: Drift['kind']): Drift => ({ key, kind, message: `${key} ${kind}`, diff: {} })

const failedDoge = task('funding-collector/doge', 'error', { attempt: 3, stop_reason: 'error', error: ERROR, stopped_at: '2026-12-21T17:20:29Z' })
const failedEth = task('funding-collector/eth', 'error', { attempt: 3, stop_reason: 'error', error: ERROR.replace('DOGE', 'ETH'), stopped_at: '2026-12-21T17:20:29Z' })
const handStopped = task('spread-watch/eth-kraken', 'stopped', { stop_reason: 'requested', stopped_at: '2026-12-21T17:20:12Z' })
const paused = task('book-recorder/btc-hl', 'stopped', { stop_reason: 'requested' })
const finished = task('dca/eth', 'stopped', { stop_reason: 'requested' })
const dogeFunding = stack('doge-funding', 'drifted', ['funding-collector/doge', 'spread-watch/doge'], { drift: [drift('funding-collector/doge', 'failed')] })
const ethWatchers = stack('eth-watchers', 'detached', ['spread-watch/eth-hl', 'spread-watch/eth-kraken'], {
  reason: 'spread-watch/eth-kraken stopped by cli', drift: [drift('spread-watch/eth-kraken', 'stopped')],
})
const btcRecorders = stack('btc-recorders', 'paused', ['book-recorder/btc-hl'], { reason: 'paused by ana' })
const btcQuote = stack('btc-quote', 'applied', ['mid/btc', 'quote/btc'])
describe('reasons', () => {
  it('keeps the first line of an error whole when it is short, and stops a long one after a clause', () => {
    expect(shortReason('ValueError: bad price\n  more lines')).toBe('ValueError: bad price')
    expect(shortReason('it just stopped')).toBe('it just stopped')
    // The part after the colon is often the useful one: a short line loses nothing.
    expect(shortReason('OrderRejected: OrderRejected(sim: insufficient margin): retrying in 5 s')).toBe('OrderRejected: OrderRejected(sim: insufficient margin): retrying in 5 s')
    // A long one stops at the last clause that fits: the task's page has the rest.
    expect(shortReason(ERROR)).toBe('RuntimeError: funding history for kraken:perp:DOGE is incomplete')
    // Never inside brackets, where the cut would leave one open; never down to the exception's name alone.
    const call = `OrderRejected: OrderRejected(sim: ${'insufficient margin, '.repeat(6)}no retry): gave up`
    expect(shortReason(call)).toBe(call)
    expect(shortReason(null)).toBe('')
  })

  it('says why a stack is not as declared, in one line', () => {
    expect(stackWhy(dogeFunding)).toBe('funding-collector/doge failed')
    expect(stackWhy(ethWatchers)).toBe('spread-watch/eth-kraken stopped by cli')
    const two = { ...dogeFunding, drift: [drift('funding-collector/doge', 'failed'), drift('spread-watch/doge', 'params')] }
    expect(stackWhy(two)).toBe('funding-collector/doge failed, spread-watch/doge runs with other params')
    const three = stack('doge-all', 'drifted', ['funding-collector/doge', 'spread-watch/doge', 'mid/doge', 'watch/doge'], { drift: [...two.drift, drift('mid/doge', 'missing')] })
    expect(stackWhy(three)).toBe('3 of 4 tasks are not as declared')
    expect(stackWhy(stack('x', 'failed', [], { reason: 'the engine refused the plan' }))).toBe('the engine refused the plan')
    // As declared, or paused with nothing running: nothing to say.
    expect(stackWhy(btcQuote)).toBeNull()
    expect(stackWhy(btcRecorders)).toBeNull()
  })
})

describe('marks', () => {
  const policy = (restart: Partial<Process['restart']>) => ({ restart: { on: 'error', delay: 2, max_attempts: null, limit: null, backoff: 1, max_delay: null, reset_after: 0, ...restart } as Process['restart'] })

  it('gives each task status its shape', () => {
    expect(taskMark(task('mid/btc'))).toEqual({ kind: 'run', label: 'running' })
    expect(taskMark(failedDoge).kind).toBe('fail')
    expect(taskMark(finished).kind).toBe('stop')
    expect(taskMark(task('mid/btc', 'starting'))).toEqual({ kind: 'busy', label: 'starting' })
    expect(taskMark(task('mid/btc', 'starting', { attempt: 2 }))).toEqual({ kind: 'busy', label: 'restarting' })
    expect(taskMark(task('mid/btc', 'stopping')).kind).toBe('busy')
    expect(taskMark(task('quote/btc', 'waiting')).kind).toBe('warn')
  })

  it('warns on a running task only while the engine says it keeps restarting it after errors', () => {
    const at = Date.parse('2026-12-21T17:20:00Z')
    const second = task('quote/sol', 'running', { attempt: 2, stop_reason: 'error', error: 'ValueError: bad price' })
    // Up for ten seconds after an error: it may fail again any moment.
    expect(failing(second, policy({ max_attempts: 3, reset_after: 60 }), at + 10_000)).toBe(true)
    expect(taskMark(second, policy({ max_attempts: 3, reset_after: 60 }), at + 10_000)).toEqual({ kind: 'warn', label: 'restarting after errors' })
    expect(tries(second, policy({ max_attempts: 3 }))).toBe('try 2 of 3')
    expect(tries(second, policy({}))).toBe('try 2')
    expect(tries({ ...second, attempt: 4 }, policy({ max_attempts: 3 }))).toBe('try 4')
    // Once it ran for as long as the engine asks before it counts it as recovered, it is a running task again.
    expect(failing(second, policy({ reset_after: 60 }), at + 61_000)).toBe(false)
    expect(taskMark(second, policy({ reset_after: 60 }), at + 61_000).kind).toBe('run')
    expect(failing(second, policy({ reset_after: 600 }), at + 61_000)).toBe(true)
    // A first try, one restarted with a task it requires, a task that is down: no warning.
    expect(tries(task('quote/sol'), policy({ max_attempts: 3 }))).toBeNull()
    const withMid = task('quote/sol', 'running', { attempt: 2, stop_reason: 'dependency' })
    expect(tries(withMid, policy({ max_attempts: 3 }))).toBeNull()
    expect(taskMark(withMid, policy({ max_attempts: 3, reset_after: 60 }), at + 10_000).kind).toBe('run')
    expect(tries(failedDoge, policy({ max_attempts: 3 }))).toBeNull()
    expect(failing(failedDoge, policy({}), at)).toBe(false)
  })

  it('gives each stack status its shape', () => {
    expect(stackMark(btcQuote)).toEqual({ kind: 'run', label: 'as declared' })
    expect(stackMark(dogeFunding)).toEqual({ kind: 'fail', label: 'drifted' })
    expect(stackMark(ethWatchers)).toEqual({ kind: 'warn', label: 'detached' })
    expect(stackMark(btcRecorders)).toEqual({ kind: 'stop', label: 'paused by ana' })
    expect(stackMark({ ...btcRecorders, drift: [drift('book-recorder/btc-hl', 'running')] }).kind).toBe('warn')
    expect(stackMark(stack('x', 'applying', [])).kind).toBe('busy')
  })
})

describe('status wording', () => {
  it('names a task status in words, quiet when it is normal', () => {
    expect(taskStatus(task('mid/btc'))).toEqual({ word: 'Running', tone: 'good' })
    expect(taskStatus(failedDoge)).toEqual({ word: 'Failed', tone: 'bad' })
    expect(taskStatus(task('mid/btc', 'starting', { attempt: 2 }))).toEqual({ word: 'Restarting, attempt 2', tone: 'info' })
    expect(taskStatus(task('quote/btc', 'waiting')).tone).toBe('warn')
    expect(taskStatus(finished)).toEqual({ word: 'Stopped', tone: 'quiet' })
  })

  it('says more about a stop when the stack knows', () => {
    expect(taskStatus(paused, btcRecorders).word).toBe('Paused with its stack')
    expect(taskStatus(handStopped, ethWatchers).word).toBe('Stopped by cli')
    expect(taskStatus(task('quote/btc', 'stopped', { stop_reason: 'dependency' }))).toEqual({ word: 'Stopped because a task it requires stopped', tone: 'warn' })
  })

  it('says how a task came to stop when the page knows who stopped it', () => {
    expect(taskStatus(finished, null, 'ended on its own')).toEqual({ word: 'Ended on its own', tone: 'quiet' })
    expect(taskStatus(handStopped, ethWatchers, 'stopped by cli').word).toBe('Stopped by cli')
  })

  it('names a stack status in words', () => {
    expect(stackStatus(btcQuote)).toEqual({ word: 'As declared', tone: 'quiet' })
    expect(stackStatus(dogeFunding)).toEqual({ word: 'Drifted', tone: 'bad' })
    expect(stackStatus(ethWatchers)).toEqual({ word: 'Detached', tone: 'warn' })
    expect(stackStatus(btcRecorders)).toEqual({ word: 'Paused by ana', tone: 'quiet' })
    expect(stackStatus({ ...btcRecorders, drift: [drift('book-recorder/btc-hl', 'running')] }).tone).toBe('warn')
  })
})

describe('small things every page shares', () => {
  it('tells time precisely near and coarsely far', () => {
    const now = Date.parse('2026-12-21T17:22:00Z')
    expect(ago('2026-12-21T17:21:55Z', now)).toEqual({ n: '', unit: 'just now' })
    expect(ago('2026-12-21T17:21:20Z', now)).toEqual({ n: '40', unit: 's ago' })
    expect(ago('2026-12-21T17:20:00Z', now)).toEqual({ n: '2', unit: 'min ago' })
    expect(ago('2026-12-21T14:00:00Z', now)).toEqual({ n: '3', unit: 'h ago' })
    expect(ago('2026-12-18T14:00:00Z', now)).toEqual({ n: '3', unit: 'd ago' })
  })

  it('tells how long something has lasted', () => {
    const now = Date.parse('2026-12-21T17:22:00Z')
    expect(since('2026-12-21T17:21:55Z', now)).toEqual({ n: '5', unit: 's' })
    expect(since('2026-12-21T16:26:00Z', now)).toEqual({ n: '56', unit: 'min' })
    expect(since('2026-12-21T17:23:00Z', now)).toEqual({ n: '0', unit: 's' })
  })

  it('calls the connection offline only when the manager stopped answering', () => {
    expect(connection('unknown', 'connecting', false)).toBe('connecting')
    expect(connection('ok', 'connected', true)).toBe('live')
    expect(connection('ok', 'polling', true)).toBe('polling')
    expect(connection('ok', 'reconnecting', true)).toBe('reconnecting')
    expect(connection('offline', 'polling', true)).toBe('offline')
  })
})

describe('how a task came to stop', () => {
  const stopped = (key: string, more: Partial<Task> = {}) => task(key, 'stopped', { stop_reason: 'requested', stopped_at: '2026-12-21T17:21:00Z', ...more })
  const byHand = (key: string, actor: string, more: Partial<StoredAction> = {}): StoredAction => ({
    ts: '2026-12-21T17:21:00Z', process: key.split('/')[0], id: key.split('/')[1], action: 'stop', actor, door: null, params: null,
    outcome: 'done', error: null, ...more,
  } as StoredAction)
  const withStack = (name: string, actor: string, key: string): StoredAction => ({
    stack: name, ts: '2026-12-21T17:21:00Z', actor, action: 'pause', plan: null, note: null,
    result: { ok: true, reason: null, steps: [{ key, action: 'stop', outcome: 'done' }] },
  } as unknown as StoredAction)

  it('says who stopped a task, from the stored history', () => {
    const t = stopped('spread-watch/eth-kraken')
    expect(stopWords(t, null, [byHand(t.key, 'cli')])).toBe('stopped by cli')
    expect(stopWords(t, null, [withStack('eth-watchers', 'ana', t.key)])).toBe('stopped with stack eth-watchers by ana')
  })

  it('says so the moment the live feed announces the stop, before the history has it', () => {
    const t = stopped('watch/btc')
    const stop = { action: 'stop' as const, key: t.key, actor: 'ui', cause: null, ts: '2026-12-21T17:21:00Z' }
    expect(stopWords(t, null, [], [stop])).toBe('stopped by ui')
    expect(stopWords(t, null, [], [{ ...stop, actor: 'stack:btc-watchers by ana' }])).toBe('stopped with stack btc-watchers by ana')
    // Not the stop of an earlier run, of another task, or one the engine made on its own.
    expect(stopWords(t, null, [], [{ ...stop, ts: '2026-12-21T17:00:00Z' }])).toBe('ended on its own')
    expect(stopWords(t, null, [], [{ ...stop, key: 'watch/eth' }])).toBe('ended on its own')
    expect(stopWords(t, null, [], [{ ...stop, action: 'auto-stop' as const, actor: 'runtime' }])).toBe('ended on its own')
  })

  it('names the required task whose stop took it down, from the feed or from its detached stack', () => {
    const t = stopped('quote/sol')
    const stop = { action: 'stop' as const, key: t.key, actor: 'ui', cause: 'mid/sol', ts: '2026-12-21T17:21:00Z' }
    expect(stopWords(t, null, [], [stop])).toBe('stopped because mid/sol stopped')
    const solPair = { ...ethWatchers, reason: 'quote/sol stopped by ui (requires mid/sol)' }
    expect(stopWords(t, solPair, [])).toBe('stopped by ui (requires mid/sol)')
    // Another task's stop in the stack's reason says nothing of this one.
    expect(stopWords(t, ethWatchers, [])).toBe('ended on its own')
  })

  it('does not take a stop of an earlier run, a refused one, or another task\'s', () => {
    const t = stopped('dca/eth')
    const history = [
      byHand('dca/btc', 'cli'),
      byHand(t.key, 'cli', { outcome: 'refused' }),
      byHand(t.key, 'cli', { ts: '2026-12-21T17:00:00Z' }),
    ]
    expect(stopWords(t, null, history)).toBe('ended on its own')
  })

  it('claims "on its own" only with the whole history in hand', () => {
    const t = stopped('dca/eth')
    const full = Array.from({ length: AUDIT_LIMIT }, () => byHand('watch/btc', 'cli'))
    expect(stopWords(t, null, full)).toBe('stopped')
    expect(stopWords(t, null, null)).toBe('stopped')
    expect(stopWords(t, null, [])).toBe('ended on its own')
  })

  it('reads the engine\'s own reasons and a paused stack before the history', () => {
    expect(stopWords(stopped('book-recorder/btc-hl'), btcRecorders, [])).toBe('paused with its stack')
    expect(stopWords(stopped('quote/btc', { stop_reason: 'dependency' }), null, [])).toBe('stopped because a task it requires stopped')
    expect(stopWords(stopped('quote/btc', { stop_reason: 'shutdown' }), null, [])).toBe('stopped with the engine')
  })
})
