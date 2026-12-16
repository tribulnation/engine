import { describe, expect, it } from 'vitest'
import type { Plan, StackState } from './types'
import {
  actions, alarm, blocked, changedFields, desiredTasks, detaches, filterStacks, fixAction, kindIssues, specChanges,
  paramErrors, planSummary, quietPause, rowNote, sortStacks, stackActor, stackOfTask, statusTone, stepGroups,
  statusWord, taskRows, why,
} from './stacks'
import fixture from './fixtures/stacks.json'

// Captured from a local engine with toy processes (no venue): every status, and real plans
// (pair stacks: book feed and hedger first, the maker on top). The pause plans were redone by
// hand when a pause came to stop every task.
const stacks = fixture.stacks as unknown as StackState[]
const blockedPlan = fixture.blocked as unknown as Plan
const resumePlan = fixture.resume as unknown as Plan
const removePlan = fixture.remove as unknown as Plan
const pausePlan = fixture.pause as unknown as Plan

function stack(name: string): StackState {
  const s = stacks.find(s => s.spec.name === name)
  if (!s) throw new Error(`no stack ${name}`)
  return s
}

describe('how a stack stands', () => {
  it('puts failed first, then the other alarms, then the quiet ones by name', () => {
    const names = sortStacks(stacks).map(s => s.spec.name)
    expect(names[0]).toBe('demo-beta')
    expect(names.slice(1, 4).sort()).toEqual(['demo-epsilon', 'demo-sigma', 'funding-alerts'])
    expect(names.indexOf('demo-delta')).toBeGreaterThan(names.indexOf('demo-chi'))
  })

  it('keeps a pause quiet and a takeover by hand loud', () => {
    expect(quietPause(stack('demo-delta'))).toBe(true)
    expect(alarm(stack('demo-delta'))).toBe(false)
    expect(alarm(stack('demo-sigma'))).toBe(true)
    expect(alarm(stack('demo-epsilon'))).toBe(true)
    expect(alarm(stack('demo-chi'))).toBe(false)
    expect(statusWord('detached')).toBe('Detached')
  })

  it('keeps a pause loud once a task of it runs, e.g. the hedger', () => {
    const message = 'hedger/delta runs while the stack is paused'
    const drift = [{ key: 'hedger/delta', kind: 'running' as const, message, diff: {} }]
    const s = { ...stack('demo-delta'), drift }
    expect(quietPause(s)).toBe(false)
    expect(alarm(s)).toBe(true)
    expect(rowNote(s)).toBe('Paused · hedger/delta running')
    expect(why(s)).toBe(message)
  })

  it('knows which hand actions detach a stack', () => {
    expect(detaches(stack('demo-chi'), 'stop')).toBe(true)
    expect(detaches(stack('demo-delta'), 'stop')).toBe(false)
    expect(detaches(stack('demo-delta'), 'start')).toBe(true)
    expect(detaches(stack('demo-chi'), 'start')).toBe(false)
    expect(detaches(stack('demo-sigma'), 'stop')).toBe(false)
  })

  it('says why in a few words per row', () => {
    expect(rowNote(stack('demo-beta'))).toBe('Failed: orders/beta')
    expect(rowNote(stack('demo-epsilon'))).toBe('hedger/epsilon restarted with other params by ops')
    expect(rowNote(stack('funding-alerts'))).toBe('funding-watch/all-venues failed')
    expect(rowNote(stack('demo-sigma'))).toBe('maker/sigma stopped by ops')
    expect(rowNote(stack('demo-delta'))).toBe('Paused by ops')
    expect(rowNote(stack('demo-chi'))).toBe('3 tasks')
    expect(why(stack('demo-chi'))).toBeNull()
  })

  it('colours a dead task red even when the stack only drifted', () => {
    expect(statusTone(stack('funding-alerts'))).toBe('st-error')
    expect(statusTone(stack('demo-epsilon'))).toBe('st-drifted')
    expect(statusTone(stack('demo-delta'))).toBe('st-stopped')
  })

  it('offers resume for a pause and apply-again for drift, failure or a takeover', () => {
    expect(fixAction(stack('demo-delta'))).toBe('resume')
    expect(fixAction(stack('demo-sigma'))).toBe('reapply')
    expect(fixAction(stack('demo-epsilon'))).toBe('reapply')
    expect(fixAction(stack('demo-beta'))).toBe('reapply')
    expect(fixAction(stack('demo-chi'))).toBeNull()
  })

  it('maps each declared task to its stack and finds stacks by task key', () => {
    expect(stackOfTask(stacks)['hedger/epsilon']).toBe('demo-epsilon')
    expect(filterStacks(stacks, 'hedger/epsilon').map(s => s.spec.name)).toEqual(['demo-epsilon'])
    expect(filterStacks(stacks, 'OPS').map(s => s.spec.name)).toEqual(['funding-alerts'])
  })

  it('puts declared and running params side by side', () => {
    const rows = taskRows(stack('demo-epsilon'))
    const hedger = rows.find(r => r.key === 'hedger/epsilon')
    expect(hedger?.declared?.size).toBe(0.1)
    expect(hedger?.live?.params.size).toBe(0.3)
    expect(hedger?.drift.map(d => d.kind)).toEqual(['params'])
    expect(taskRows(stack('demo-sigma')).find(r => r.key === 'maker/sigma')?.live?.status).toBe('stopped')
  })

  it('takes a task\'s status from the task feed: the stack\'s own copy lags a restart within policy', () => {
    const rows = taskRows(stack('demo-epsilon'), [{ process: 'maker', id: 'epsilon', status: 'starting', params: { spread_bps: 9 } }])
    const maker = rows.find(r => r.key === 'maker/epsilon')
    expect(maker?.live?.status).toBe('starting')
    expect(maker?.live?.params).toEqual({ spread_bps: 9 })
    expect(rows.find(r => r.key === 'hedger/epsilon')?.live?.status).toBe('running')
  })
})

describe('plans and edits', () => {
  it('says what changed in a stored spec', () => {
    const a = stack('demo-epsilon').spec
    expect(specChanges(a, a)).toEqual([])
    expect(specChanges(a, { ...a, labels: {}, owner: 'ops' })).toEqual(['labels', 'owner'])
    expect(specChanges(a, { ...a, tasks: a.tasks.slice(1) })).toEqual(['tasks'])
    const k = { ...a, kind: 'pair', params: { a: 1, b: { c: 2, d: 3 } } }
    expect(specChanges(k, { ...k, params: { b: { d: 3, c: 2 }, a: 1 } })).toEqual([])
    expect(specChanges(a, k)).toEqual(['kind', 'params'])
    expect(specChanges(k, { ...k, params: { a: 2, b: {} } })).toEqual(['params'])
  })
})

describe('plans', () => {
  it('is blocked by any error, never by a warning', () => {
    expect(blocked(blockedPlan)).toBe(true)
    expect(blocked({ ...blockedPlan, errors: [], warnings: [{ id: 'engine.busy', message: 'm', data: {}, level: 'warning' }] })).toBe(false)
  })

  it('orders steps stops first, then start layers', () => {
    const groups = stepGroups(blockedPlan)
    expect(groups[0].title).toBe('Stop')
    expect(groups[0].steps.map(s => s.key)).toContain('hedger/epsilon')
    expect(groups.slice(1).every(g => g.title.startsWith('Start'))).toBe(true)
    expect(actions(resumePlan).map(s => s.key)).toEqual(['maker/sigma'])
  })

  it('says what a plan does in one line', () => {
    expect(planSummary(resumePlan)).toBe('Starts 1 task')
    expect(planSummary(removePlan)).toBe('Stops 3 tasks')
    expect(planSummary(pausePlan)).toBe('Stops 3 tasks')
    expect(planSummary({ ...pausePlan, steps: [] })).toBe('Nothing to stop: no task of the stack runs')
    expect(planSummary({ ...resumePlan, steps: resumePlan.steps.filter(s => s.action === 'unchanged') }))
      .toBe('Every task already runs as declared')
    expect(planSummary({ ...blockedPlan, steps: [] })).toBe('Nothing can change until the errors are fixed')
  })

  it('reads field errors of invalid params by task and field', () => {
    const plan = {
      ...resumePlan,
      errors: [{
        id: 'engine.invalid-params', message: 'm',
        data: { key: 'maker/x', errors: [{ loc: ['coin'], msg: 'Field required' }] }, level: 'error',
      }],
    } as Plan
    expect(paramErrors(plan)).toEqual({ 'maker/x': { coin: 'Field required' } })
  })
})

describe('class stack issues', () => {
  it('reads the invalid params of a kind by loc path', () => {
    const plan = {
      ...fixture.resume,
      errors: [{
        id: 'engine.invalid-stack-params', message: 'm', level: 'error',
        data: { kind: 'pair', errors: [{ loc: ['legs', 0, 'size'], msg: 'too big' }, { loc: [], msg: 'odd' }] },
      }],
    } as unknown as Plan
    expect(kindIssues(plan)).toEqual({ 'legs.0.size': 'too big', '': 'odd' })
    expect(kindIssues(fixture.blocked as unknown as Plan)).toEqual({})
    // A tagged union's variant is in the loc, as the form's inputs under it are.
    const tagged = {
      ...plan,
      errors: [{ ...plan.errors[0], data: { kind: 'market-group', errors: [{ loc: ['makers', 0, 'market-maker', 'market'], msg: 'Field required' }] } }],
    } as unknown as Plan
    expect(kindIssues(tagged)).toEqual({ 'makers.0.market-maker.market': 'Field required' })
    expect(kindIssues(null)).toEqual({})
  })
})

describe('editing', () => {
  it('finds changed fields, treating a cleared input as the default', () => {
    expect(changedFields({ a: 1, b: 'x' }, { a: 2, b: 'x' })).toEqual(['a'])
    expect(changedFields({ a: 1 }, { a: 1, c: '' })).toEqual([])
  })

  it('declares the kept rows, blank inputs left to their defaults', () => {
    expect(desiredTasks([
      { process: 'maker', id: 'chi', values: { coin: 'chi', spread_bps: null }, removed: false },
      { process: 'hedger', id: 'chi', values: {}, removed: true },
    ])).toEqual([{ process: 'maker', id: 'chi', params: { coin: 'chi' } }])
  })
})

describe('stackActor', () => {
  it('names the stack and who applied it', () => {
    expect(stackActor('stack:chi by ui')).toEqual({ stack: 'chi', by: 'ui' })
    expect(stackActor('stack:chi by st-hedger/chi')).toEqual({ stack: 'chi', by: 'st-hedger/chi' })
  })
  it('reads the older actor without who', () => {
    expect(stackActor('stack:chi')).toEqual({ stack: 'chi', by: null })
  })
  it('is null for other actors', () => {
    expect(stackActor('ui')).toBeNull()
    expect(stackActor('st-hedger/chi')).toBeNull()
  })
})
