// @vitest-environment jsdom
// The plan and confirm flow of a stack write that has no form (resume, pause, remove, release) against a fake engine:
// plan, a blocked plan, confirm with the token, a 409 with the new plan, an apply that stopped part way, and where the
// result shows afterwards. Editing and creating a stack are pages: `form/StackForm.test.ts`.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import StackWrite from './StackWrite.svelte'
import { lastWrite } from '$lib/pages/stacks/result'
import { processes, selectedStack, setStacks, stacks, stacksLoaded, stackWrite } from '$lib/stores'
import { toasts } from '$lib/ui/toast'
import { fakeEngine, mount, settle } from '$lib/testing'
import type { Call, Reply } from '$lib/testing'
import type { Plan, StackState } from '$lib/types'
import fixture from '$lib/fixtures/stacks.json'

const all = fixture.stacks as unknown as StackState[]
const blockedPlan = fixture.blocked as unknown as Plan
const changed = fixture.changed.detail.plan as unknown as Plan
const realFetch = globalThis.fetch

let target: HTMLElement
let current: StackState | null
let writes: Reply[]
let calls: Call[]

function stack(name: string): StackState {
  return all.find(s => s.spec.name === name)!
}

/** The blocked plan without its errors. */
const clearPlan: Plan = { ...blockedPlan, token: 'tok-2', errors: [] }

beforeEach(() => {
  setStacks(all)
  current = stack('demo-epsilon')
  writes = []
  calls = fakeEngine(c => {
    if (c.method === 'GET') return current ? { json: current } : { status: 404, json: { detail: 'no such stack' } }
    const r = writes.shift()
    if (!r) throw new Error(`unexpected ${c.method} ${c.path}`)
    return r
  })
})

afterEach(() => {
  target?.remove()
  globalThis.fetch = realFetch
  stacks.set([])
  processes.set([])
  stacksLoaded.set(false)
  stackWrite.set(null)
  selectedStack.set(null)
  lastWrite.set(null)
  toasts.set([])
  vi.mocked(goto).mockClear()
})

function open(props: { mode: 'resume' | 'pause' | 'remove' | 'release', name: string }) {
  target = mount(StackWrite, props).target
}

function button(text: string | RegExp): HTMLButtonElement {
  const b = [...target.querySelectorAll('button')].find(b => typeof text === 'string' ? b.textContent?.trim() === text : text.test(b.textContent ?? ''))
  if (!b) throw new Error(`no button ${text}: ${[...target.querySelectorAll('button')].map(b => b.textContent?.trim()).join(' | ')}`)
  return b
}

async function click(text: string | RegExp) {
  button(text).click()
  await settle()
}

/** The dialog's last button is the one that goes on: review the plan, confirm it, plan again. */
const primary = () => target.querySelector<HTMLButtonElement>('footer .btn:last-child')!
const said = () => get(toasts).map(t => t.message)
/** A result where every step of `plan` went through. */
const allDone = (plan: Plan) => ({ ok: true, reason: null, steps: plan.steps.map(s => ({ key: s.key, action: s.action, outcome: 'done', error: null })) })
const writesSent = () => calls.filter(c => c.method !== 'GET')

/** The plan in the dialog, a line per task it touches: "stop maker/epsilon" */
const steps = () => [...target.querySelectorAll('.step')].map(s => s.textContent!.replace(/\s+/g, ' ').trim())
/** What the dialog says besides the plan's own lines */
const says = () => [...target.querySelectorAll('p.say')].map(s => s.textContent!.replace(/\s+/g, ' ').trim())

describe('StackWrite', () => {
  it('plans, confirms with the token, shows a 409 plan, then a failed apply', async () => {
    writes = [{ json: { plan: clearPlan } }]
    open({ mode: 'resume', name: 'demo-epsilon' })
    await settle()
    expect(writesSent()[0].body).toBeUndefined()
    expect(writesSent()[0].query.confirm).toBeUndefined()
    // As short as a task's dialog: a title, the plan's lines, two buttons.
    expect(target.querySelector('[role="dialog"] h2')?.textContent?.trim()).toBe('Apply demo-epsilon again')
    expect(primary().textContent?.trim()).toBe('Apply')
    expect(says()).toEqual([])

    // The task moved meanwhile: the engine answers with the new plan.
    writes.push({ status: 409, json: { detail: { message: 'the plan changed since it was confirmed', reason: 'changed', plan: changed } } })
    await click('Apply')
    expect(writesSent()[1].query.confirm).toBe('tok-2')
    expect(writesSent()[1].body).toBeUndefined()
    // What the first plan did and this one does not is named, so the reader does not have to compare the two.
    expect(says()).toEqual(['The plan changed since you read it. Nothing was applied. No longer in it: stop maker/epsilon, stop hedger/epsilon, start maker/epsilon-chi.'])
    expect(target.querySelector('.step .new')).not.toBeNull()
    // Enter must not apply a plan that was not read: the focus is on the button that changes nothing.
    expect(document.activeElement?.textContent?.trim()).toBe('Cancel')

    const step = changed.steps.find(s => s.action !== 'unchanged')!
    writes.push({ json: { plan: changed, result: { ok: false, reason: `${step.key} not running after 3s`, steps: [{ key: step.key, action: step.action, outcome: 'failed', error: 'not running after 3s' }] } } })
    await click('Apply')
    expect(writesSent()[2].query.confirm).toBe(changed.token)
    expect(target.querySelector('.end.failed')?.textContent).toBe('failed')
    expect(says()).toEqual([`It stopped part way: ${step.key} not running after 3s. The stack is marked failed.`])
    expect(get(stackWrite)).toBeNull()
    expect(said()).toEqual([])

    // From a part-done apply the way on is a fresh plan, not the old token.
    writes.push({ json: { plan: { ...changed, token: 'tok-9' } } })
    await click('Plan again')
    expect(writesSent()[3].query.confirm).toBeUndefined()
    expect(says()).toEqual([])
    expect(target.querySelector('.end.failed')).toBeNull()
    expect(primary().textContent?.trim()).toBe('Apply')
  })

  it('says what went through in a toast, on the stack\'s own page as anywhere else', async () => {
    const plan = fixture.resume as unknown as Plan
    current = stack('demo-sigma')
    writes = [{ json: { plan } }, { json: { plan, result: allDone(plan) } }]
    selectedStack.set('demo-sigma')
    open({ mode: 'resume', name: 'demo-sigma' })
    await settle()
    expect(steps()).toEqual(['start maker/sigma'])
    expect(target.querySelector('.rest')?.textContent).toBe('2 unchanged')
    await click('Apply')
    expect(get(stackWrite)).toBeNull()
    // No line that stays on the page: the page shows the stack as it is now.
    expect(get(lastWrite)).toBeNull()
    expect(said()).toEqual(['Applied demo-sigma again. Started maker/sigma, left 2 as they were.'])
    toasts.set([])

    target.remove()
    lastWrite.set(null)
    selectedStack.set(null)
    writes = [{ json: { plan } }, { json: { plan, result: allDone(plan) } }]
    open({ mode: 'resume', name: 'demo-sigma' })
    await settle()
    await click('Apply')
    expect(said()).toEqual(['Applied demo-sigma again. Started maker/sigma, left 2 as they were.'])
    expect(get(lastWrite)).toBeNull()
  })

  it('says a removed stack is gone in a toast, since its page is too', async () => {
    const plan = fixture.remove as unknown as Plan
    current = stack('demo-chi')
    writes = [{ json: { plan } }, { json: { plan, result: allDone(plan) } }]
    selectedStack.set('demo-chi')
    open({ mode: 'remove', name: 'demo-chi' })
    await settle()
    expect(writesSent()[0]).toMatchObject({ method: 'DELETE', path: '/stacks/demo-chi' })
    expect(steps()).toHaveLength(3)
    expect(steps().every(s => s.startsWith('stop '))).toBe(true)
    await click('Remove')
    expect(said()).toEqual(['Removed demo-chi. Stopped 3 tasks.'])
    expect(get(lastWrite)).toBeNull()
  })

  it('says so when the engine gives no plan, and asks again on request', async () => {
    writes = [{ status: 500, json: { detail: 'manager is restarting' } }]
    open({ mode: 'resume', name: 'demo-epsilon' })
    await settle()
    expect(target.querySelector('[role="alert"]')?.textContent).toBe('The engine gave no plan: manager is restarting')
    writes.push({ json: { plan: clearPlan } })
    await click('Ask again')
    expect(target.querySelector('[role="alert"]')).toBeNull()
    expect(primary().disabled).toBe(false)
    expect(primary().textContent?.trim()).toBe('Apply')
  })

  it('blocks on an error: it is said in a line, and there is nothing to confirm', async () => {
    writes = [{ json: { plan: blockedPlan } }]
    open({ mode: 'resume', name: 'demo-epsilon' })
    await settle()
    expect(target.querySelector('.say.bad')?.textContent).toContain('size: Input should be less than or equal to 0.05')
    expect(primary().disabled).toBe(true)
  })

  it('pauses through a plan: every task stops, then the token', async () => {
    const pausePlan = fixture.pause as unknown as Plan
    const alpha = stack('demo-alpha')
    current = alpha
    writes = [{ json: { plan: pausePlan } }]
    open({ mode: 'pause', name: 'demo-alpha' })
    await settle()
    expect(writesSent()[0]).toMatchObject({ method: 'POST', path: '/stacks/demo-alpha/pause', body: undefined })
    expect(writesSent()[0].query.confirm).toBeUndefined()
    // The lines say it: no sentence about what a pause is, none that names a kind of task.
    expect(steps()).toEqual(['stop maker/alpha', 'stop hedger/alpha', 'stop book-feed/alpha'])
    expect(target.querySelectorAll('[role="dialog"] p')).toHaveLength(0)
    expect(document.activeElement?.textContent?.trim()).toBe('Cancel')

    const done = pausePlan.steps.map(s => ({ key: s.key, action: 'stop', outcome: 'done', error: null }))
    const result = { ok: true, reason: null, steps: done }
    writes.push({ json: { plan: pausePlan, result, stack: { ...alpha, status: 'paused', reason: 'paused by ui' } } })
    await click('Pause')
    expect(writesSent()[1].query.confirm).toBe(pausePlan.token)
    expect(get(stackWrite)).toBeNull()
    expect(said()).toEqual(['Paused demo-alpha. Stopped 3 tasks.'])
  })

  it('keeps one line for a release: its tasks are not stopped', async () => {
    const plan = { ...(fixture.remove as unknown as Plan), steps: [] }
    current = stack('demo-chi')
    writes = [{ json: { plan } }]
    open({ mode: 'release', name: 'demo-chi' })
    await settle()
    expect(writesSent()[0]).toMatchObject({ method: 'DELETE', path: '/stacks/demo-chi', query: { release: 'true' } })
    expect(says()).toEqual(['Its tasks keep running, unmanaged.'])
    expect(primary().textContent?.trim()).toBe('Release')
  })
})
