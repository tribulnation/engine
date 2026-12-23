// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'
import { mount } from '$lib/testing'
import PlanView from './PlanView.svelte'
import { processes } from '$lib/stores'
import type { ApplyResult, Plan, Process, ProcessSchema } from '$lib/types'
import fixture from '$lib/fixtures/stacks.json'

const blockedPlan = fixture.blocked as unknown as Plan
const resumePlan = fixture.resume as unknown as Plan
const changedPlan = fixture.changed.detail.plan as unknown as Plan

let target: HTMLElement

afterEach(() => {
  target?.remove()
  processes.set([])
})

function show(props: { plan: Plan, result?: ApplyResult | null, previous?: Plan | null, said?: Plan['errors'] }) {
  target = mount(PlanView, props).target
}

/** The plan's lines, a task each: "stop maker/epsilon" */
const steps = () => [...target.querySelectorAll('.step')].map(s => s.textContent!.replace(/\s+/g, ' ').trim())
const rest = () => target.querySelector('.rest')?.textContent

describe('PlanView', () => {
  it('says what blocks a plan and what is only to know in a line each, with the field errors of invalid params', () => {
    const warning = { id: 'engine.auto-start', message: 'book-feed/chi starts first: maker/epsilon-chi requires it', data: {}, level: 'warning' as const }
    show({ plan: { ...blockedPlan, warnings: [warning] } })
    const says = [...target.querySelectorAll('.say')]
    expect(says.map(f => f.classList.contains('bad'))).toEqual([true, false])
    expect(says[0].textContent).toContain('size: Input should be less than or equal to 0.05')
    expect(says[1].textContent).toBe(warning.message)
    // No headings, no badges: the lines are the plan.
    expect(target.querySelectorAll('h2, h3, h4, input')).toHaveLength(0)
  })

  it('leaves out a finding the form shows on its cells', () => {
    show({ plan: blockedPlan, said: blockedPlan.errors })
    expect(target.querySelector('.say')).toBeNull()
  })

  it('lists the tasks it touches in the order it runs, stops first, and counts the rest', () => {
    show({ plan: blockedPlan })
    expect(steps()).toEqual(['stop maker/epsilon', 'stop hedger/epsilon', 'start maker/epsilon-chi'])
    expect(rest()).toBe('1 unchanged')
  })

  it('shows a pause: a stop for every task, nothing else', () => {
    show({ plan: fixture.pause as unknown as Plan })
    expect(steps()).toEqual(['stop maker/alpha', 'stop hedger/alpha', 'stop book-feed/alpha'])
    expect(rest()).toBeUndefined()
  })

  it('shows what a restart changes, old to new, under the name the form has for it, and what it interrupts', () => {
    // The process titles the param "Size": the form's cell is `size`, and so is the plan's line.
    const schema = { properties: { size: { type: 'number', title: 'Size' } } }
    processes.set([{ name: 'hedger', schema: schema as unknown as ProcessSchema } as Process])
    show({ plan: changedPlan })
    const hedger = [...target.querySelectorAll('.step')].find(s => s.textContent?.includes('hedger/epsilon'))!
    expect(hedger.querySelector('.chg')?.textContent).toBe('size 0.3 0.1')
    expect(hedger.querySelector('.chg s')?.textContent).toBe('0.3')
    expect(hedger.querySelector('.chg b')?.textContent).toBe('0.1')
    // The task it interrupts has a line of its own here: that says it.
    expect(hedger.querySelector('.note')).toBeNull()
    target.remove()
    show({ plan: { ...changedPlan, steps: changedPlan.steps.map(s => s.key === 'maker/epsilon' ? { ...s, action: 'unchanged' as const } : s) } })
    expect(target.querySelector('.note')?.textContent).toBe('interrupts maker/epsilon')
  })

  it('shows each step\'s outcome once applied, and marks steps new since the last plan', () => {
    const result: ApplyResult = { ok: false, reason: 'x', steps: [{ key: 'maker/sigma', action: 'create', outcome: 'failed', error: 'not running after 3s' }] }
    show({ plan: resumePlan, result, previous: { ...resumePlan, steps: [] } })
    expect(target.querySelector('.end.failed')?.textContent).toBe('failed')
    expect(target.querySelector('.note.bad')?.textContent).toBe('not running after 3s')
    expect(target.querySelector('.step .new')?.textContent).toBe('new')
    expect(rest()).toBe('2 unchanged')
  })

  it('counts the tasks that stay instead of listing them, however many', () => {
    const stay = resumePlan.steps.find(s => s.action === 'unchanged')!
    const many = Array.from({ length: 12 }, (_, i) => ({ ...stay, id: `t${i}`, key: `book-feed/t${i}` }))
    show({ plan: { ...resumePlan, steps: [...resumePlan.steps.filter(s => s.action !== 'unchanged'), ...many] } })
    expect(steps()).toHaveLength(1)
    expect(rest()).toBe('12 unchanged')
  })

  it('says so when a plan changes nothing', () => {
    show({ plan: { ...resumePlan, steps: resumePlan.steps.filter(s => s.action === 'unchanged') } })
    expect(steps()).toEqual([])
    expect(rest()).toBe('Every task runs as declared.')
  })
})
