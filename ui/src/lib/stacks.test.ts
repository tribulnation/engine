import { describe, expect, it } from 'vitest'
import type { ApplyResult, Drift, FormField, Plan, StackState } from './types'
import {
  actions, alarm, blocked, detaches, doneSentence, driftLine, filterStacks, fixAction, planChanges, quietPause,
  sortStacks, specChanges, stackActor, stackOfTask, taskRows,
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
const changedPlan = fixture.changed.detail.plan as unknown as Plan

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
  })

  it('keeps a pause loud once a task of it runs, e.g. the hedger', () => {
    const message = 'hedger/delta runs while the stack is paused'
    const drift = [{ key: 'hedger/delta', kind: 'running' as const, message, diff: {} }]
    const s = { ...stack('demo-delta'), drift }
    expect(quietPause(s)).toBe(false)
    expect(alarm(s)).toBe(true)
  })

  it('knows which hand actions detach a stack', () => {
    expect(detaches(stack('demo-chi'), 'stop')).toBe(true)
    expect(detaches(stack('demo-delta'), 'stop')).toBe(false)
    expect(detaches(stack('demo-delta'), 'start')).toBe(true)
    expect(detaches(stack('demo-chi'), 'start')).toBe(false)
    expect(detaches(stack('demo-sigma'), 'stop')).toBe(false)
  })

  it('says what is off with a task without repeating its name, in the first line of the engine\'s message', () => {
    const failed = stack('funding-alerts').drift[0]
    expect(driftLine(failed)).toMatch(/^failed with no restart left: RuntimeError: /)
    expect(driftLine(failed)).not.toContain('funding-watch/all-venues')
    expect(driftLine(stack('demo-epsilon').drift[0])).toBe('runs with other params')
    expect(driftLine(stack('demo-sigma').drift[0])).toBe('stopped (requested)')
    const long: Drift = { key: 'a/b', kind: 'failed', message: 'a/b failed: E: one: two: three\nTraceback', diff: {} }
    expect(driftLine(long)).toBe('failed: E: one: two: three')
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

  it('tells a plan that changed from the one that was read: what is new in it and what left it', () => {
    expect(planChanges(resumePlan, resumePlan)).toEqual({ added: new Set(), dropped: [] })
    const moved = { ...resumePlan, steps: resumePlan.steps.map(s => s.key === 'hedger/sigma' ? { ...s, action: 'restart' as const } : s) }
    expect([...planChanges(resumePlan, moved).added]).toEqual(['hedger/sigma'])
    expect(planChanges(resumePlan, moved).dropped).toEqual([])
    const gone = { ...resumePlan, steps: resumePlan.steps.map(s => ({ ...s, action: 'unchanged' as const })) }
    expect(planChanges(resumePlan, gone).dropped.map(s => s.key)).toEqual(['maker/sigma'])
    expect(planChanges(resumePlan, gone).added.size).toBe(0)
  })

  it('says what an apply did, by name while the names fit', () => {
    const steps = (plan: Plan, outcome: 'done' | 'failed' | 'skipped' = 'done') =>
      plan.steps.map(s => ({ key: s.key, action: s.action, outcome, error: null }))
    const result = (plan: Plan): Pick<ApplyResult, 'steps'> => ({ steps: steps(plan) })
    expect(doneSentence(result(resumePlan))).toBe('Started maker/sigma, left 2 as they were.')
    expect(doneSentence(result(removePlan))).toBe('Stopped 3 tasks.')
    expect(doneSentence(result(changedPlan))).toBe('Restarted hedger/epsilon and maker/epsilon, left 1 as it was.')
    expect(doneSentence({ steps: steps(resumePlan).filter(s => s.action === 'unchanged') })).toBe('Nothing had to change.')
    expect(doneSentence({ steps: [] })).toBe('Done.')
    expect(doneSentence({ steps: steps(removePlan, 'failed') })).toBe('Done.')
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
