import { describe, expect, it } from 'vitest'
import { countTasks, defaultText, fmtRpc, handlerWhen, loopWhen, matches, processMark, requiredBy, summary, tasksOf, typeText, unwrap } from './process'
import fixture from '$lib/graph.fixture.json'
import type { FormField, Process, ProcessGraph, Task, TaskStatus } from '$lib/types'
import { formFields } from '$lib/utils'

const task = (key: string, status: TaskStatus = 'running'): Task => ({
  process: key.split('/')[0], id: key.split('/')[1], key, status, params: {}, attempt: 1, start: 1,
  stop_reason: null, error: null, traceback: null, started_at: null, stopped_at: null,
})

const field = (more: Partial<FormField>): FormField => ({ key: 'x', title: 'X', type: 'string', enum: [], default: undefined, required: false, ...more })

const procs = (fixture as unknown as ProcessGraph).processes.map((declaration): Process => ({
  name: declaration.name, description: declaration.doc, schema: {}, restart: declaration.restart,
  class_name: declaration.type, module: 'procs', requirements: [], states: [], streams: [], rpcs: [], declaration,
}))

describe('a process in one line', () => {
  it('is the first sentence of its description', () => {
    expect(summary('Keep one bid resting below the mid of a market.')).toBe('Keep one bid resting below the mid of a market.')
    expect(summary('Buy `notional` of `market` every `interval`.\n\nAn error restarts the task.')).toBe('Buy `notional` of `market` every `interval`.')
    expect(summary('Record a book. Log every record: the noisy one.')).toBe('Record a book.')
  })

  it('joins hard-wrapped lines and does not stop at a decimal or an abbreviation', () => {
    expect(summary('How far below the mid to bid, as a\nfraction (0.01 is 1%).')).toBe('How far below the mid to bid, as a fraction (0.01 is 1%).')
    expect(summary('Trade, e.g. on a timer. Then stop.')).toBe('Trade, e.g. on a timer.')
  })

  it('is empty without a description', () => {
    expect(summary(null)).toBe('')
  })

  it('unwraps paragraphs but keeps lists and blank lines', () => {
    expect(unwrap('one\ntwo\n\n- a\n- b')).toBe('one two\n\n- a\n- b')
  })
})

describe('the list', () => {
  const quote = { name: 'quote', class_name: 'Quote', description: 'Keep one bid resting.' } as Process

  it('searches names, classes and descriptions, whatever the case', () => {
    expect(matches(quote, '')).toBe(true)
    expect(matches(quote, ' QUO ')).toBe(true)
    expect(matches(quote, 'resting')).toBe(true)
    expect(matches(quote, 'funding')).toBe(false)
  })

  it('counts a process\'s live and failed tasks; a stopped one is neither', () => {
    const tasks = [task('quote/btc'), task('quote/sol', 'starting'), task('quote/eth', 'error'), task('quote/old', 'stopped'), task('mid/btc')]
    expect(countTasks(tasks, 'quote')).toEqual({ live: 2, failed: 1 })
    expect(countTasks(tasks, 'dca')).toEqual({ live: 0, failed: 0 })
  })

  it('marks a process by its tasks: failed before running, nothing when none runs', () => {
    const tasks = [task('quote/btc'), task('quote/eth', 'error'), task('mid/btc'), task('dca/old', 'stopped')]
    expect(processMark(tasks, 'quote')).toEqual({ kind: 'fail', label: '1 failed' })
    expect(processMark(tasks, 'mid')).toEqual({ kind: 'run', label: '1 running' })
    expect(processMark(tasks, 'dca')).toEqual({ kind: 'stop', label: 'none running' })
  })

  it('lists a process\'s tasks failed first, then on their way, running, stopped', () => {
    const tasks = [task('quote/z'), task('quote/old', 'stopped'), task('quote/a'), task('quote/eth', 'error'), task('quote/new', 'waiting'), task('mid/btc')]
    expect(tasksOf(tasks, 'quote').map(t => t.id)).toEqual(['eth', 'new', 'a', 'z', 'old'])
  })
})

describe('the declaration', () => {
  it('finds who requires a process', () => {
    expect(requiredBy(procs, 'allocator').map(d => d.process).sort()).toEqual(['grid', 'market-maker', 'twap'])
    expect(requiredBy(procs, 'grid')).toEqual([])
  })

  it('says what a param takes in words', () => {
    expect(typeText(field({ type: 'enum', enum: ['buy', 'sell'] }))).toBe('buy or sell')
    expect(typeText(field({ type: 'boolean' }))).toBe('yes or no')
    expect(typeText(field({ type: 'string', hint: 'duration' }))).toBe('duration')
    expect(typeText(field({ type: 'number', decimal: true }))).toBe('decimal')
    expect(typeText(field({ type: 'array', item: 'market-spec' }))).toBe('list of market specs')
    expect(typeText(field({ type: 'market' }))).toBe('market')
  })

  it('writes a default as the operator would, its unit apart', () => {
    expect(defaultText(field({ key: 'min_rate_bps', type: 'number', decimal: true, default: '0.5' }))).toEqual({ value: '0.5', unit: 'bps' })
    expect(defaultText(field({ hint: 'duration', default: 'PT10S' }))).toEqual({ value: '10', unit: 's' })
    expect(defaultText(field({ hint: 'duration', default: 'PT1M30S' }))).toEqual({ value: '1m 30s' })
    expect(defaultText(field({ type: 'boolean', default: false }))).toEqual({ value: 'no' })
    expect(defaultText(field({ default: 'hl::BTC' }))).toEqual({ value: 'hl::BTC', unit: undefined })
    expect(defaultText(field({ required: true }))).toBeNull()
    expect(defaultText(field({ default: null }))).toBeNull()
  })

  it('reads a real schema\'s fields', () => {
    const orders = procs.find(p => p.name === 'orders')!
    const fields = formFields({ schema: { properties: Object.fromEntries(orders.declaration.params.map(p => [p.name, p.schema])), required: orders.declaration.params.filter(p => p.required).map(p => p.name) } })
    expect(fields.map(f => [f.key, defaultText(f)?.value ?? null])).toContainEqual(['market', null])
  })

  it('writes an RPC as it is called', () => {
    const rpc = procs.flatMap(p => p.declaration.rpcs)[0]
    expect(fmtRpc(rpc)).toMatch(new RegExp(`^${rpc.name}\\(.*\\)`))
    expect(fmtRpc({ name: 'take', line: 1, args: [{ name: 'qty', type: 'Decimal', keyword: false }, { name: 'limit', type: 'Decimal | None', keyword: true, default: null }], returns: 'Fill', timeout: 5, doc: null }))
      .toBe('take(qty: Decimal, *, limit: Decimal | None = None) -> Fill')
  })

  it('says when a loop runs and what a handler handles', () => {
    expect(loopWhen({ name: 'tick', line: 1, every: 1, wake: [], doc: null })).toBe('every 1s')
    expect(loopWhen({ name: 'tick', line: 1, every: 'self.params.every', wake: [{ require: 'orders', member: 'fills' }], doc: null })).toBe('every self.params.every, woken by orders.fills')
    expect(loopWhen({ name: 'run', line: 1, every: null, wake: [], doc: null })).toBe('')
    expect(handlerWhen({ name: 'requote', source: { require: 'source', member: 'mid' }, line: 1, all: false, kind: 'state', doc: null })).toBe('the latest value of source.mid')
    expect(handlerWhen({ name: 'on_fill', source: { require: 'orders', member: 'fills' }, line: 1, all: true, kind: 'stream', doc: null })).toBe('each item of orders.fills, in order, per task it requires')
  })
})
