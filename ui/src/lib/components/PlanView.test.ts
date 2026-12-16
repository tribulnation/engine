// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'
import { tick } from 'svelte'
import type { ComponentProps, ComponentType, SvelteComponent } from 'svelte'
import { mount as mountIn } from '$lib/testing'
import PlanView from './PlanView.svelte'
import StackList from './StackList.svelte'
import { setStacks, stacks, stacksLoaded } from '$lib/stores'
import type { ApplyResult, Plan, StackState } from '$lib/types'
import fixture from '$lib/fixtures/stacks.json'

const blockedPlan = fixture.blocked as unknown as Plan
const resumePlan = fixture.resume as unknown as Plan

let target: HTMLElement

afterEach(() => {
  target?.remove()
  stacks.set([])
  stacksLoaded.set(false)
})

function mount<C extends SvelteComponent>(Comp: ComponentType<C>, props: ComponentProps<C>): C {
  const m = mountIn(Comp, props)
  target = m.target
  return m.component
}

describe('PlanView', () => {
  it('shows errors as blocks and warnings apart, with the field errors of invalid params', () => {
    const warning = { id: 'engine.auto-start', message: 'book-feed/chi starts first: maker/epsilon-chi requires it', data: {}, level: 'warning' as const }
    mount(PlanView, { plan: { ...blockedPlan, warnings: [warning] } })
    const blocks = [...target.querySelectorAll('.f-block')]
    expect(blocks.length).toBe(1)
    expect(blocks[0].querySelector('.f-sev')?.textContent).toBe('Blocks')
    expect(blocks[0].querySelector('.f-err')?.textContent).toBe('size: Input should be less than or equal to 0.05')
    const warns = [...target.querySelectorAll('.f-warn')]
    expect(warns.map(w => w.querySelector('.f-sev')?.textContent)).toEqual(['Warning'])
    expect(warns[0].textContent).toContain('engine.auto-start')
    expect(target.querySelector('input')).toBeNull()
    expect(target.querySelector('.label')?.textContent).toBe('Stop')
  })

  it('shows a pause: the stops of every task, the hedger too', () => {
    mount(PlanView, { plan: fixture.pause as unknown as Plan })
    expect(target.querySelector('.label')?.textContent).toBe('Stop')
    for (const key of ['maker/alpha', 'hedger/alpha', 'book-feed/alpha']) expect(target.textContent).toContain(key)
    expect(target.textContent).not.toContain('keeps running')
  })

  it('shows each step\'s outcome once applied, and marks steps new since the last plan', () => {
    const result: ApplyResult = { ok: false, reason: 'x', steps: [{ key: 'maker/sigma', action: 'create', outcome: 'failed', error: 'not running after 3s' }] }
    mount(PlanView, { plan: resumePlan, result, previous: { ...resumePlan, steps: [] } })
    expect(target.querySelector('.o-failed')?.textContent).toBe('Failed')
    expect(target.querySelector('.s-err')?.textContent).toBe('not running after 3s')
    expect(target.textContent).toContain('new in this plan')
    expect(target.querySelector('.unchanged summary')?.textContent).toBe('2 tasks already as declared')
  })
})

describe('StackList', () => {
  it('lists the stacks that need a look first, the quiet ones after', async () => {
    setStacks(fixture.stacks as unknown as StackState[])
    mount(StackList, {})
    await tick()
    const sections = [...target.querySelectorAll('.sec .label')].map(l => l.textContent)
    expect(sections).toEqual(['Needs a look', 'As declared or paused'])
    const names = [...target.querySelectorAll('.row-name')].map(n => n.textContent)
    expect(names[0]).toBe('demo-beta')
    expect(names.slice(4)).toContain('demo-delta')
  })

  it('says so when there are no stacks', async () => {
    setStacks([])
    mount(StackList, {})
    await tick()
    expect(target.textContent).toContain('No stacks yet')
  })
})
