// @vitest-environment jsdom
// The plan and confirm flow of a stack write against a fake engine: plan, a blocked plan,
// confirm with the token, a 409 with the new plan, a failed apply.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { get } from 'svelte/store'
import StackWrite from './StackWrite.svelte'
import { processes, setStacks, stacks, stacksLoaded, stackWrite } from '$lib/stores'
import { fakeEngine, mount, settle } from '$lib/testing'
import type { Call, Reply } from '$lib/testing'
import type { Plan, Process, ProcessSchema, StackKind, StackState } from '$lib/types'
import fixture from '$lib/fixtures/stacks.json'
import stackKinds from '$lib/fixtures/stack-kinds.json'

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

/** The fake catalogue's answer for one asset: only `bitcoin` is catalogued. */
function assetReply(id: string): Reply {
  return id === 'bitcoin'
    ? { json: { id: 'bitcoin', symbol: 'CHI', name: 'Bitcoin', accounts: ['hl'] } }
    : { status: 404, json: { detail: `Asset '${id}' not catalogued.` } }
}

/** The blocked plan without its errors. */
const clearPlan: Plan = { ...blockedPlan, token: 'tok-2', errors: [] }

beforeEach(() => {
  setStacks(all)
  current = stack('demo-epsilon')
  writes = []
  calls = fakeEngine(c => {
    if (c.method === 'GET' && c.path === '/stack-kinds') return { json: stackKinds }
    if (c.method === 'GET' && c.path.startsWith('/assets/')) return assetReply(c.path.slice('/assets/'.length))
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
})

function open(props: { mode: 'create' | 'edit' | 'resume' | 'pause', name: string | null, focus?: string | null }) {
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

async function type(input: HTMLInputElement, value: string) {
  input.value = value
  input.dispatchEvent(new Event('input'))
  await settle()
}

const primary = () => target.querySelector<HTMLButtonElement>('.modal-foot .btn.primary')!
const writesSent = () => calls.filter(c => c.method !== 'GET')

describe('StackWrite', () => {
  it('plans, confirms with the token, shows a 409 plan, then a failed apply', async () => {
    writes = [{ json: { plan: clearPlan } }]
    open({ mode: 'resume', name: 'demo-epsilon' })
    await settle()
    expect(writesSent()[0].body).toBeUndefined()
    expect(writesSent()[0].query.confirm).toBeUndefined()
    expect(primary().textContent?.trim()).toBe('Apply again')

    // The task moved meanwhile: the engine answers with the new plan.
    writes.push({ status: 409, json: { detail: { message: 'the plan changed since it was confirmed', reason: 'changed', plan: changed } } })
    await click('Apply again')
    expect(writesSent()[1].query.confirm).toBe('tok-2')
    expect(writesSent()[1].body).toBeUndefined()
    expect(target.querySelector('.notice')?.textContent).toContain('The plan changed since you reviewed it')
    expect(target.textContent).toContain('new in this plan')

    const step = changed.steps.find(s => s.action !== 'unchanged')!
    writes.push({ json: { plan: changed, result: { ok: false, reason: `${step.key} not running after 3s`, steps: [{ key: step.key, action: step.action, outcome: 'failed', error: 'not running after 3s' }] } } })
    await click('Apply again')
    expect(writesSent()[2].query.confirm).toBe(changed.token)
    expect(target.querySelector('.o-failed')?.textContent).toBe('Failed')
    expect(target.textContent).toContain('The stack is marked failed')
  })

  it('blocks on an error: nothing to confirm, only changing the stack', async () => {
    writes = [{ json: { plan: blockedPlan } }]
    open({ mode: 'resume', name: 'demo-epsilon' })
    await settle()
    expect(target.querySelector('.f-block')?.textContent).toContain('size: Input should be less than or equal to 0.05')
    expect(target.querySelector('.chip.c-red')?.textContent).toBe('Blocked')
    expect(primary().disabled).toBe(true)
    expect(target.querySelector('.foot-why')?.textContent).toContain('errors above')
  })

  it('flags invalid params of the last plan back in the editor', async () => {
    writes = [{ json: { plan: blockedPlan } }]
    open({ mode: 'edit', name: 'demo-epsilon' })
    await settle()
    await click('Remove')
    await click('Review plan')
    expect(primary().disabled).toBe(true)
    await click('Back to edit')
    expect(target.textContent).toContain('The last plan found invalid params')
  })

  it('stops before overwriting a change made elsewhere (labels), and starts again from it', async () => {
    writes = [{ json: { plan: clearPlan } }]
    open({ mode: 'edit', name: 'demo-epsilon' })
    await settle()
    await click('Remove')
    await click('Review plan')
    expect(primary().disabled).toBe(false)

    const epsilon = stack('demo-epsilon')
    current = { ...epsilon, spec: { ...epsilon.spec, labels: { coin: 'epsilon', desk: 'b' } } }
    await click(primary().textContent!.trim())
    expect(writesSent()).toHaveLength(1)
    expect(target.querySelector('.stale')?.textContent).toContain('changed elsewhere since you opened this (labels)')
    expect(primary().disabled).toBe(true)

    await click('Start again from the stored stack')
    expect(target.querySelector('.stale')).toBeNull()
    await click('Remove')
    writes.push({ json: { plan: clearPlan } })
    await click('Review plan')
    expect((writesSent().at(-1)!.body as { labels: unknown }).labels).toEqual({ coin: 'epsilon', desk: 'b' })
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
    expect(target.querySelector('.sum-main')?.textContent).toBe('Stops 3 tasks')
    expect(target.textContent).toContain('Every task of the stack stops, dependents first, hedgers too.')
    expect(target.textContent).not.toContain('keeps running')

    const steps = pausePlan.steps.map(s => ({ key: s.key, action: 'stop', outcome: 'done', error: null }))
    const result = { ok: true, reason: null, steps }
    writes.push({ json: { plan: pausePlan, result, stack: { ...alpha, status: 'paused', reason: 'paused by ui' } } })
    await click('Stop 3 tasks and pause')
    expect(writesSent()[1].query.confirm).toBe(pausePlan.token)
    expect(get(stackWrite)).toBeNull()
  })

  it('says a task param holds unfinished JSON, not a number', async () => {
    const schema = { properties: { venue: { type: 'string' }, depth: { type: 'integer' }, extra: { type: 'object', additionalProperties: true, default: {} } } }
    processes.set([{ name: 'book-feed', schema: schema as unknown as ProcessSchema } as Process])
    open({ mode: 'edit', name: 'demo-epsilon', focus: 'book-feed/epsilon' })
    await settle()
    await type(target.querySelector<HTMLInputElement>('#stk-book-feed_epsilon-depth')!, '20')
    const extra = target.querySelector<HTMLTextAreaElement>('#stk-book-feed_epsilon-extra')!
    extra.value = '{"a": '
    extra.dispatchEvent(new Event('input'))
    await settle()
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    expect(extra.closest('.fg')!.querySelector('.ferr')?.textContent).toBe('Not valid JSON.')
  })

  it('opens the task it was sent for', async () => {
    open({ mode: 'edit', name: 'demo-epsilon', focus: 'maker/epsilon' })
    await settle()
    expect(target.querySelector('.task.focus .t-key')?.textContent).toBe('maker/epsilon')
  })
})

describe('StackWrite, class stacks', () => {
  const kind = (stackKinds as unknown as StackKind[])[0]
  /** A plan the engine blocks on the params, at their `loc` paths. */
  const invalid: Plan = {
    ...clearPlan, steps: [], token: 'tok-3',
    errors: [{
      id: 'engine.invalid-stack-params', message: 'market-group: invalid params: 2 error(s)', level: 'error',
      data: { kind: 'market-group', errors: [
        { loc: ['hedger', 'market'], msg: 'Field required', type: 'missing' },
        { loc: ['bogus'], msg: 'Extra inputs are not permitted', type: 'extra_forbidden' },
      ] },
    }],
  }

  const input = (id: string) => target.querySelector<HTMLInputElement | HTMLTextAreaElement>(`#${id}`)!

  it('creates from a kind: its form, no task editor, only the fields set', async () => {
    current = null
    open({ mode: 'create', name: null })
    await settle()
    expect(calls.some(c => c.path === '/stack-kinds')).toBe(true)
    expect(target.textContent).toContain('Add task')
    await click('Market group')
    expect(target.textContent).not.toContain('Add task')
    expect(target.querySelector('.kp-doc')?.textContent).toContain("One asset's hedger with its makers.")
    // A label is the field's name; its type and what the value looks like are on hover.
    expect(target.querySelector('label[for="kp-hedger-max_notional"]')?.textContent?.trim()).toBe('Max notional')
    expect(target.querySelector('label[for="kp-hedger-max_notional"]')?.getAttribute('title')).toContain('decimal')
    expect(target.querySelector('label[for="kp-asset"]')?.getAttribute('title')).toContain('Catalogue asset ID')
    expect(target.querySelector('.kp .chip')).toBeNull()

    await type(input('sw-name') as HTMLInputElement, 'chi')
    await type(input('kp-asset') as HTMLInputElement, 'chi')
    await type(input('kp-hedger-slippage') as HTMLInputElement, '0.0030')
    await type(input('kp-hedger-max_notional') as HTMLInputElement, '5000')
    input('kp-extra').value = '{"a": 1}'
    input('kp-extra').dispatchEvent(new Event('input'))
    await settle()

    writes = [{ json: { plan: invalid } }]
    await click('Review plan')
    expect(writesSent()[0]).toMatchObject({ method: 'PUT', path: '/stacks/chi' })
    expect(writesSent()[0].body).toEqual({
      kind: 'market-group',
      params: { asset: 'chi', hedger: { slippage: '0.0030' }, extra: { a: 1 } },
      owner: null, labels: {}, description: null,
    })
    expect(target.querySelector('.f-block')?.textContent).toContain('hedger.market: Field required')
    expect(primary().disabled).toBe(true)

    await click('Back to edit')
    expect(target.textContent).toContain('The last plan found invalid params')
    const market = target.querySelector('label[for="kp-hedger-market"]')!.closest('.field')!
    expect(market.querySelector('.ferr')?.textContent).toBe('Field required')
    expect(target.querySelector('.kp > .alert')?.textContent).toContain('bogus: Extra inputs are not permitted')
    expect(input('kp-hedger-slippage').value).toBe('0.0030')
  })

  it('names a new stack after its asset until a name is typed', async () => {
    current = null
    open({ mode: 'create', name: null })
    await settle()
    const name = input('sw-name') as HTMLInputElement
    expect(target.querySelector('label[for="sw-name"]')?.textContent).toContain('e.g. demo-chi')
    await click('Market group')
    expect(target.querySelector('label[for="sw-name"]')?.textContent).toContain('follows the asset')
    await type(input('kp-asset') as HTMLInputElement, 'bitcoin')
    expect(name.value).toBe('bitcoin')
    expect(target.querySelector('.ap-named')?.textContent).toBe('Bitcoin·CHI')
    // An uncatalogued asset names it too.
    await type(input('kp-asset') as HTMLInputElement, 'chi')
    expect(name.value).toBe('chi')
    expect(target.querySelector('.ap-unknown')).not.toBeNull()

    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(writesSent()[0]).toMatchObject({ method: 'PUT', path: '/stacks/chi', body: { params: { asset: 'chi' } } })
    await click('Back to edit')

    // A typed name stays, whatever the asset.
    await type(name, 'chi-main')
    await type(input('kp-asset') as HTMLInputElement, 'bitcoin')
    expect(name.value).toBe('chi-main')
  })

  it('drops a name it filled in when the kind changes, and leaves a typed one', async () => {
    current = null
    open({ mode: 'create', name: null })
    await settle()
    const name = input('sw-name') as HTMLInputElement
    await click('Market group')
    await type(input('kp-asset') as HTMLInputElement, 'bitcoin')
    expect(name.value).toBe('bitcoin')
    await click('Tasks')
    expect(name.value).toBe('')

    await type(name, 'mine')
    await click('Market group')
    await type(input('kp-asset') as HTMLInputElement, 'bitcoin')
    expect(name.value).toBe('mine')
  })

  it('refuses JSON that does not parse before asking for a plan', async () => {
    current = null
    open({ mode: 'create', name: null })
    await settle()
    await click('Market group')
    await type(input('sw-name') as HTMLInputElement, 'chi')
    input('kp-extra').value = '{"a": '
    input('kp-extra').dispatchEvent(new Event('input'))
    await settle()
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    const extra = target.querySelector('label[for="kp-extra"]')!.closest('.field')!
    expect(extra.querySelector('.ferr')?.textContent).toBe('Not valid JSON.')
  })

  it('says a group holds an unfinished input in general terms', async () => {
    current = null
    open({ mode: 'create', name: null })
    await settle()
    await click('Market group')
    await type(input('sw-name') as HTMLInputElement, 'chi')
    await click('+ Add maker')
    const overrides = target.querySelector<HTMLTextAreaElement>('[id^="kp-makers-"][id$="-overrides"]')!
    overrides.value = '{"a": '
    overrides.dispatchEvent(new Event('input'))
    await settle()
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    const makers = target.querySelector('label[for="kp-makers"]')!.closest('.field')!
    expect(makers.querySelector(':scope > .f-bot > .ferr')?.textContent).toBe('An input in it is not a number or JSON yet.')
    expect(makers.textContent).toContain('Not valid JSON yet.')
  })

  it('drops the task editor\'s unfinished text when a kind is picked', async () => {
    const schema = { properties: { depth: { type: 'integer' } } }
    processes.set([{ name: 'book-feed', schema: schema as unknown as ProcessSchema } as Process])
    current = null
    open({ mode: 'create', name: null })
    await settle()
    await click(/Add task/)
    await click('book-feed')
    await type(input('stk-add-id') as HTMLInputElement, 'chi')
    await click('Add book-feed/chi')
    await type(input('stk-book-feed_chi-depth') as HTMLInputElement, 'abc')
    await click('Market group')
    await type(input('sw-name') as HTMLInputElement, 'chi')
    await type(input('kp-asset') as HTMLInputElement, 'chi')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(target.querySelector('.foot-err')).toBeNull()
    expect(writesSent()).toHaveLength(1)
    expect((writesSent()[0].body as { kind: string }).kind).toBe('market-group')
  })

  it('loads the kind\'s form when starting again from a stack that became a class stack', async () => {
    writes = [{ json: { plan: clearPlan } }]
    open({ mode: 'edit', name: 'demo-epsilon' })
    await settle()
    expect(calls.some(c => c.path === '/stack-kinds')).toBe(false)
    await click('Remove')
    await click('Review plan')
    const epsilon = stack('demo-epsilon')
    current = { ...epsilon, spec: { ...epsilon.spec, kind: 'market-group', params: { asset: 'epsilon' }, tasks: [] } }
    await click(primary().textContent!.trim())
    await click('Start again from the stored stack')
    expect(target.textContent).not.toContain('Loading the Market group form')
    expect(input('kp-asset').value).toBe('epsilon')
  })

  it('edits a class stack by its params, keeping what was stored', async () => {
    const epsilon = stack('demo-epsilon')
    const params = { asset: 'epsilon', hedger: { market: 'hl::EPSILON' }, makers: [{ market: 'hl::EPSILON', quote: { size: '50' } }] }
    // Stored as sent, a value at its default included: the edit sends only what differs from the defaults.
    const stored = { ...params, extra: {} }
    current = { ...epsilon, spec: { ...epsilon.spec, kind: 'market-group', params: stored } }
    setStacks([current, ...all.filter(s => s !== epsilon)])
    open({ mode: 'edit', name: 'demo-epsilon' })
    await settle()
    expect(target.querySelector('.kind-of')?.textContent).toContain('Market group')
    expect(target.querySelector('.kind-of .kind-name')?.getAttribute('title')).toBe('market-group')
    expect(target.textContent).not.toContain('Add task')
    expect(input('kp-asset').value).toBe('epsilon')
    expect(primary().disabled).toBe(true)

    const killed = input('kp-killed') as HTMLInputElement
    killed.click()
    await settle()
    expect(primary().disabled).toBe(false)
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(writesSent()[0].body).toEqual({
      kind: 'market-group',
      params: { ...params, killed: true },
      owner: epsilon.spec.owner, labels: epsilon.spec.labels, description: epsilon.spec.description,
    })
  })
})
