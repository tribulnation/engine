// @vitest-environment jsdom
// Declaring and editing a stack against a fake engine: what is sent, the plan before anything is applied, the token,
// a plan that changed or is blocked, an apply that stopped part way, a change made elsewhere, and a kind's form.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { beforeNavigate, goto } from '$app/navigation'
import StackForm from './StackForm.svelte'
import { lastWrite } from '$lib/pages/stacks/result'
import { processes, setStacks, stacks, stacksLoaded } from '$lib/stores'
import { toasts } from '$lib/ui/toast'
import { fakeEngine, settle } from '$lib/testing'
import type { Call, Reply } from '$lib/testing'
import type { Plan, Process, ProcessSchema, StackState } from '$lib/types'
import fixture from '$lib/fixtures/stacks.json'
import stackKinds from '$lib/fixtures/stack-kinds.json'
import { pathKey } from './model'

const all = fixture.stacks as unknown as StackState[]
const blockedPlan = fixture.blocked as unknown as Plan
const changed = fixture.changed.detail.plan as unknown as Plan
const realFetch = globalThis.fetch

let target: HTMLElement
let current: StackState | null
let writes: Reply[]
let calls: Call[]

const stack = (name: string): StackState => all.find(s => s.spec.name === name)!
const epsilon = stack('demo-epsilon')

/** The fake catalogue's answer for one asset: only `bitcoin` is catalogued. */
function assetReply(id: string): Reply {
  return id === 'bitcoin'
    ? { json: { id: 'bitcoin', symbol: 'CHI', name: 'Bitcoin', accounts: ['hl'] } }
    : { status: 404, json: { detail: `Asset '${id}' not catalogued.` } }
}

/** The blocked plan without its errors. */
const clearPlan: Plan = { ...blockedPlan, token: 'tok-2', errors: [] }
const proc = (name: string, properties: Record<string, unknown>, required: string[] = []) =>
  ({ name, description: null, schema: { type: 'object', properties, required } as unknown as ProcessSchema }) as unknown as Process
const PROCS = [
  proc('book-feed', { venue: { type: 'string' }, depth: { type: 'integer', default: 10 }, extra: { type: 'object', additionalProperties: true, default: {} } }),
  proc('hedger', { coin: { type: 'string' }, venue: { type: 'string' }, size: { type: 'number' }, max_position: { type: 'number', default: 2 } }, ['coin']),
  proc('maker', { coin: { type: 'string' }, venue: { type: 'string' }, spread_bps: { type: 'number', default: 5 }, size: { type: 'number' } }, ['coin']),
]

beforeEach(() => {
  setStacks(all)
  stacksLoaded.set(true)
  processes.set(PROCS)
  current = epsilon
  writes = []
  calls = fakeEngine(c => {
    if (c.method === 'GET' && c.path === '/stack-kinds') return { json: stackKinds }
    if (c.method === 'GET' && c.path.startsWith('/assets/')) return assetReply(c.path.slice('/assets/'.length))
    if (c.method === 'GET' && (c.path === '/assets' || c.path.startsWith('/markets'))) return { json: [] }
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
  lastWrite.set(null)
  toasts.set([])
  vi.mocked(goto).mockClear()
  vi.mocked(beforeNavigate).mockClear()
})

/** Open the form; a plan can be applied as soon as it is in, unless the test is about the wait. */
function open(props: { name?: string | null, focus?: string | null, guard?: number } = {}) {
  target = document.createElement('div')
  document.body.appendChild(target)
  new StackForm({ target, props: { guard: 0, ...props }, context: new Map([['refresh', async () => {}]]) })
}

function button(text: string | RegExp): HTMLButtonElement {
  const b = [...target.querySelectorAll('button')].find(b => typeof text === 'string' ? (b.textContent?.trim() === text || b.getAttribute('aria-label') === text) : text.test(b.textContent ?? ''))
  if (!b) throw new Error(`no button ${text}: ${[...target.querySelectorAll('button')].map(b => b.textContent?.trim() || b.getAttribute('aria-label')).join(' | ')}`)
  return b
}

async function click(text: string | RegExp) {
  button(text).click()
  await settle()
}

const cell = (...path: (string | number)[]) => {
  const el = target.querySelector<HTMLTextAreaElement>(`[data-k="${pathKey(path)}"] textarea`)
  if (!el) throw new Error(`no cell ${path.join('.')}`)
  return el
}
async function type(el: HTMLTextAreaElement | HTMLInputElement, value: string) {
  el.focus()
  el.value = value
  el.dispatchEvent(new Event('input', { bubbles: true }))
  await settle()
  el.blur()
  await settle()
}
/** Owner and description sit folded at the end of the form until asked for. */
const about = () => click('+ owner and description')
/** Add a task of `process` from the list that "+ task" opens. */
async function addTask(process: string) {
  await click('+ task')
  target.querySelector<HTMLElement>(`[data-process="${process}"]`)!.click()
  await settle()
}
const name = () => target.querySelector<HTMLInputElement>('input[aria-label="Stack name"]')!
const primary = () => target.querySelector<HTMLButtonElement>('[data-form-bar] .btn.primary')!
const label = () => primary().textContent!.trim()
const bar = () => target.querySelector('[data-form-bar]')!.textContent!.replace(/\s+/g, ' ').trim()
/** The plan in the bar, a line per task it touches: "stop maker/epsilon" */
const steps = () => [...target.querySelectorAll('[data-form-bar] .step')].map(s => s.textContent!.replace(/\s+/g, ' ').trim())
const msg = (...path: (string | number)[]) => cell(...path).closest('.cell')!.querySelector('.msg')?.textContent
const writesSent = () => calls.filter(c => c.method !== 'GET')
const body = (i = -1) => writesSent().at(i)!.body as Record<string, unknown>
/** A result where every step of `plan` went through. */
const allDone = (plan: Plan) => ({ ok: true, reason: null, steps: plan.steps.map(s => ({ key: s.key, action: s.action, outcome: 'done', error: null })) })

describe('editing a stack of tasks', () => {
  it('is a table per process, a column per task, with its id on the first row', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    expect(target.querySelector('h1')!.textContent!.replace(/\s+/g, ' ').trim()).toBe('edit demo-epsilon')
    expect([...target.querySelectorAll('h2')].map(h => h.textContent)).toEqual(['book-feed', 'hedger', 'maker'])
    expect(cell('maker', 0, 'id').value).toBe('epsilon')
    expect(cell('maker', 0, 'spread_bps').value).toBe('6.5')
    // The tasks come first. Who owns the stack is one row at the end, until asked for.
    expect(target.querySelector(`[data-k="${pathKey(['owner'])}"]`)).toBeNull()
    await about()
    expect(cell('owner').value).toBe('desk')
    expect(document.activeElement).toBe(cell('owner'))
    const order = [...target.querySelectorAll('[data-k]')].map(e => e.getAttribute('data-k'))
    expect(order.indexOf(pathKey(['owner']))).toBeGreaterThan(order.indexOf(pathKey(['maker', 0, 'spread_bps'])))
    expect(label()).toBe('No changes')
    expect(primary().getAttribute('aria-disabled')).toBe('true')
    // Nothing to review yet: the button asks the engine for nothing.
    primary().click()
    await settle()
    expect(writesSent()).toEqual([])
  })

  it('sends the tasks as declared with what was edited, a removed one left out, a new one last', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    await type(cell('maker', 0, 'spread_bps'), '8')
    // A cleared cell is not sent; one cleared that held its default is no change, and stays as stored.
    await type(cell('maker', 0, 'venue'), '')
    await type(cell('book-feed', 0, 'depth'), '')
    await click('Remove hedger 1')
    await click('Duplicate maker 1')
    await type(cell('maker', 1, 'id'), 'epsilon-2')
    await about()
    await type(cell('description'), '')
    expect(bar()).toContain('5 changes')

    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(writesSent()).toHaveLength(1)
    expect(writesSent()[0]).toMatchObject({ method: 'PUT', path: '/stacks/demo-epsilon' })
    expect(writesSent()[0].query.confirm).toBeUndefined()
    expect(body()).toEqual({
      tasks: [
        { process: 'book-feed', id: 'epsilon', params: { venue: 'sim_a:perp', depth: 10 } },
        { process: 'maker', id: 'epsilon', params: { coin: 'epsilon', spread_bps: 8, size: 0.1 } },
        { process: 'maker', id: 'epsilon-2', params: { coin: 'epsilon', spread_bps: 8, size: 0.1 } },
      ],
      owner: 'desk', labels: { coin: 'epsilon' }, description: null,
    })
  })

  it('shows the engine\'s plan over the button, applies exactly it by its token, and opens the stack', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    await click('Remove hedger 1')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    // What the engine answered, nothing else: a line per task it touches and a count of the rest, in the bar.
    const plan = target.querySelector<HTMLElement>('[data-form-bar] .plan')!
    expect(steps()).toEqual(['stop maker/epsilon', 'stop hedger/epsilon', 'start maker/epsilon-chi'])
    expect(plan.querySelector('.rest')!.textContent).toBe('1 unchanged')
    expect(plan.querySelectorAll('h3, .sum')).toHaveLength(0)
    expect(label()).toBe('Apply changes')
    // The plan has the focus, not the button: Enter never applies what was not read.
    expect(document.activeElement).toBe(plan)

    writes.push({ json: { plan: clearPlan, result: allDone(clearPlan) } })
    await click('Apply changes')
    expect(writesSent()[1].query.confirm).toBe('tok-2')
    expect(writesSent()[1].body).toEqual(writesSent()[0].body)
    // Said in a toast, which leaves: no line is left on the stack's page.
    expect(get(lastWrite)).toBeNull()
    expect(get(toasts).at(-1)!.message).toMatch(/^Applied demo-epsilon\./)
    // The form is done with: Back from the stack's page does not return to it.
    expect(goto).toHaveBeenCalledWith('/stacks/demo-epsilon', { replaceState: true })
  })

  it('does not apply on a second click that came before the plan could be read', async () => {
    open({ name: 'demo-epsilon', guard: 60_000 })
    await settle()
    await click('Remove hedger 1')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    await click('Apply changes')
    expect(writesSent()).toHaveLength(1)
  })

  it('asks for a new plan once anything is edited after the plan', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    await click('Remove hedger 1')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(label()).toBe('Apply changes')
    await type(cell('maker', 0, 'spread_bps'), '9')
    expect(steps()).toEqual([])
    expect(label()).toBe('Review plan')
    writes.push({ json: { plan: clearPlan } })
    await click('Review plan')
    expect(writesSent()[1].query.confirm).toBeUndefined()
  })

  it('shows the plan the engine answers a confirm with, and leaves for the stack\'s page when an apply stops part way', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    await click('Remove hedger 1')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    // The task moved meanwhile: the engine answers with the new plan.
    writes.push({ status: 409, json: { detail: { message: 'the plan changed since it was confirmed', reason: 'changed', plan: changed } } })
    await click('Apply changes')
    expect(writesSent()[1].query.confirm).toBe('tok-2')
    const note = target.querySelector('.say.changed')!
    expect(note.textContent).toContain('The plan changed since you read it')
    expect(note.textContent).toContain('Nothing was applied')
    expect([...target.querySelectorAll('[data-form-bar] .step')].filter(x => x.querySelector('.new')).length).toBeGreaterThan(0)
    expect(note.textContent).toContain('No longer in it: stop maker/epsilon, stop hedger/epsilon, start maker/epsilon-chi.')
    expect(goto).not.toHaveBeenCalled()

    // The engine stores the stack as edited before its first step: one that stops part way is the stack's to show,
    // and "Apply again" there carries on. The form has nothing left to send.
    const step = changed.steps.find(s => s.action !== 'unchanged')!
    writes.push({ json: { plan: changed, result: { ok: false, reason: `${step.key} not running after 3s`, steps: [{ key: step.key, action: step.action, outcome: 'failed', error: 'not running after 3s' }] } } })
    await click('Apply changes')
    expect(writesSent()[2].query.confirm).toBe(changed.token)
    expect(get(lastWrite)).toMatchObject({ name: 'demo-epsilon', title: 'It stopped part way', detail: `${step.key} not running after 3s`, bad: true })
    expect(goto).toHaveBeenCalledWith('/stacks/demo-epsilon', { replaceState: true })
  })

  it('says so when the engine gives no plan', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    await click('Remove hedger 1')
    writes = [{ status: 500, json: { detail: 'manager is restarting' } }]
    await click('Review plan')
    expect(target.querySelector('.ferr')!.textContent).toBe('The engine gave no plan: manager is restarting')
    writes.push({ json: { plan: clearPlan } })
    await click('Review plan')
    expect(target.querySelector('.ferr')).toBeNull()
    expect(label()).toBe('Apply changes')
  })

  it('puts the params the engine does not accept back on their cells, and applies nothing', async () => {
    const invalid: Plan = {
      ...clearPlan,
      errors: [{
        id: 'engine.invalid-params', message: 'maker/epsilon: invalid params: 1 error(s)', level: 'error',
        data: { key: 'maker/epsilon', errors: [{ type: 'less_than_equal', loc: ['size'], msg: 'Input should be less than or equal to 0.05', input: 0.1 }] },
      }],
    } as unknown as Plan
    open({ name: 'demo-epsilon' })
    await settle()
    await click('Remove hedger 1')
    writes = [{ json: { plan: invalid } }]
    await click('Review plan')
    expect(msg('maker', 0, 'size')).toBe('Input should be less than or equal to 0.05')
    // Said once, where it is fixed: the plan does not repeat it.
    expect(target.querySelector('[data-form-bar] .say')).toBeNull()
    expect(target.textContent!.split('Input should be less than or equal to 0.05')).toHaveLength(2)
    // There is nothing to apply: the button asks for a plan again.
    expect(label()).toBe('Review plan')
    expect(bar()).toContain('1 to fix')
  })

  it('says what blocks the plan when no cell holds it', async () => {
    const message = "maker/epsilon belongs to stack 'demo-chi'; a task belongs to at most one stack"
    open({ name: 'demo-epsilon' })
    await settle()
    await click('Remove hedger 1')
    writes = [{ json: { plan: { ...clearPlan, errors: [{ id: 'engine.task-owned', message, data: {}, level: 'error' }] } } }]
    await click('Review plan')
    expect(target.querySelector('[data-form-bar] .say.bad')?.textContent).toBe(message)
    expect(label()).toBe('Review plan')
  })

  it('stops before overwriting a change made elsewhere (labels), and starts again from it', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    await click('Remove hedger 1')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(label()).toBe('Apply changes')

    current = { ...epsilon, spec: { ...epsilon.spec, labels: { coin: 'epsilon', desk: 'b' } } }
    await click('Apply changes')
    expect(writesSent()).toHaveLength(1)
    expect(target.querySelector('.say.warn')?.textContent).toContain('changed elsewhere since you opened this (labels)')
    expect(target.querySelector('.say.warn')?.textContent).toContain('Nothing was applied.')
    expect(label()).toBe('Review plan')

    await click('Start again from the stored stack')
    expect(target.querySelector('.say.warn')).toBeNull()
    await click('Remove hedger 1')
    writes.push({ json: { plan: clearPlan } })
    await click('Review plan')
    expect(body().labels).toEqual({ coin: 'epsilon', desk: 'b' })
  })

  it('says a cell holds text that is no JSON, and asks the engine for nothing', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    await type(cell('book-feed', 0, 'depth'), '20')
    await type(cell('book-feed', 0, 'extra'), '{"a": ')
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    expect(msg('book-feed', 0, 'extra')).toBe('not valid JSON')
    expect(bar()).toContain('1 to fix')
  })

  it('refuses a task named twice, and one without an id', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    await click('Duplicate maker 1')
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    expect(cell('maker', 1, 'id').getAttribute('aria-invalid')).toBe('true')
    await type(cell('maker', 1, 'id'), 'epsilon')
    expect(msg('maker', 1, 'id')).toBe('maker/epsilon is already in this stack.')
  })

  it('goes to the task it was opened for', async () => {
    open({ name: 'demo-epsilon', focus: 'maker/epsilon' })
    await settle()
    expect(document.activeElement).toBe(cell('maker', 0, 'id'))
  })

  it('adds a task of a process the stack has none of, from the processes of the engine', async () => {
    processes.set([...PROCS, proc('orders', { venue: { type: 'string' }, depth: { type: 'integer', default: 10 } }, ['venue'])])
    open({ name: 'demo-epsilon' })
    await settle()
    await click('+ task')
    // The same list as on "start task": what the stack has none of, one line on what each does, no native select.
    expect(target.querySelector('select')).toBeNull()
    expect([...target.querySelectorAll<HTMLElement>('[data-process]')].map(r => r.dataset.process)).toEqual(['orders'])
    target.querySelector<HTMLElement>('[data-process="orders"]')!.click()
    await settle()
    expect(target.querySelector('[data-process]')).toBeNull()
    expect([...target.querySelectorAll('h2')].map(h => h.textContent)).toEqual(['book-feed', 'hedger', 'maker', 'orders'])
    await type(cell('orders', 0, 'id'), 'epsilon')
    await type(cell('orders', 0, 'venue'), 'sim_a:perp')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect((body().tasks as unknown[]).at(-1)).toEqual({ process: 'orders', id: 'epsilon', params: { venue: 'sim_a:perp', depth: 10 } })
  })

  it('keeps the params of a process this engine lacks, each as JSON', async () => {
    processes.set([])
    open({ name: 'demo-epsilon' })
    await settle()
    expect(cell('maker', 0, 'spread_bps').value).toBe('6.5')
    await type(cell('maker', 0, 'spread_bps'), '7')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect((body().tasks as unknown[])[2]).toEqual({ process: 'maker', id: 'epsilon', params: { coin: 'epsilon', venue: 'sim_b:perp', spread_bps: 7, size: 0.1 } })
  })

  it('asks before leaving with changes, in the bar', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    const guard = vi.mocked(beforeNavigate).mock.calls.at(-1)![0]
    const nav = () => ({ to: { url: new URL('http://engine/stacks') }, willUnload: false, cancel: vi.fn() }) as unknown as Parameters<typeof guard>[0]
    // Nothing changed: leaving is free.
    const free = nav()
    guard(free)
    expect(free.cancel).not.toHaveBeenCalled()

    await click('Remove hedger 1')
    const held = nav()
    guard(held)
    await settle()
    expect(held.cancel).toHaveBeenCalled()
    expect(bar()).toContain('Leave and lose 1 change?')
    await click('Keep editing')
    expect(bar()).not.toContain('Leave and lose')
    expect(goto).not.toHaveBeenCalled()
    guard(nav())
    await settle()
    await click('Leave')
    expect(goto).toHaveBeenCalledWith('/stacks')
  })

  it('keeps a param named id apart from the task\'s id, also for a process this engine does not have', async () => {
    const ghost = { process: 'ghost', id: 'a', params: { id: 'x', n: 1 } }
    current = { ...epsilon, spec: { ...epsilon.spec, tasks: [...epsilon.spec.tasks, ghost] } }
    setStacks([current, ...all.filter(s => s !== epsilon)])
    open({ name: 'demo-epsilon' })
    await settle()
    expect(cell('ghost', 0, '@id').value).toBe('a')
    await about()
    await type(cell('owner'), 'ops')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect((body().tasks as unknown[]).at(-1)).toEqual(ghost)
  })

  it('finds owner and description only by their own names, and never for a word of the tasks', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    const find = target.querySelector<HTMLInputElement>('input.find')!
    const names = () => [...target.querySelectorAll('.row .nm')].map(n => n.textContent)
    await type(find, 'spread')
    expect(names()).toEqual(['id', 'spread_bps'])
    await type(find, 'owner')
    expect(names()).toEqual(['owner'])
    await type(find, '')
    expect(target.querySelector(`[data-k="${pathKey(['owner'])}"]`)).toBeNull()
  })

  it('numbers the tasks of a process only where there is more than one', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    const heads = () => [...target.querySelectorAll('.hrow > div > .n')].map(n => n.textContent?.trim())
    expect(heads()).toEqual([])
    // A single one is still duplicated and removed from its head.
    expect(button('Duplicate maker 1')).toBeTruthy()
    expect(button('Remove maker 1')).toBeTruthy()
    await click('Duplicate maker 1')
    expect(heads()).toEqual(['1', '2'])
  })

  it('says so for a stack that is not there', async () => {
    open({ name: 'nope' })
    await settle()
    expect(target.textContent).toContain('There is no stack named nope.')
  })
})

describe('a new stack', () => {
  it('is named in its title, lists its tasks, and is created by its plan', async () => {
    current = null
    open()
    await settle()
    expect(calls.some(c => c.path === '/stack-kinds')).toBe(true)
    // Without a name the engine is asked for nothing.
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    expect(target.querySelector('.terr')!.textContent).toContain('Name the stack with letters, digits')
    await type(name(), 'demo-alpha')
    await click('Review plan')
    expect(target.querySelector('.terr')!.textContent).toBe('A stack named demo-alpha already exists.')

    await type(name(), 'fresh')
    await addTask('book-feed')
    await type(cell('book-feed', 0, 'id'), 'chi')
    await type(cell('book-feed', 0, 'venue'), 'sim_a:perp')
    await about()
    await type(cell('owner'), 'desk')
    // Once one of them is set the two stay in sight, and the way to them is gone.
    expect([...target.querySelectorAll('button')].some(b => b.textContent?.trim() === '+ owner and description')).toBe(false)
    writes = [{ json: { plan: clearPlan } }, { json: { plan: clearPlan, result: allDone(clearPlan) } }]
    await click('Review plan')
    expect(writesSent()[0]).toMatchObject({ method: 'PUT', path: '/stacks/fresh' })
    expect(body(0)).toEqual({
      // A new task starts from its process's defaults, sent as they are.
      tasks: [{ process: 'book-feed', id: 'chi', params: { venue: 'sim_a:perp', depth: 10, extra: {} } }],
      owner: 'desk', labels: {}, description: null,
    })
    await click('Create stack')
    expect(writesSent()[1].query.confirm).toBe('tok-2')
    expect(get(lastWrite)).toBeNull()
    expect(get(toasts).at(-1)!.message).toMatch(/^Created fresh\./)
    expect(goto).toHaveBeenCalledWith('/stacks/fresh', { replaceState: true })
  })

  it('stops when a stack of that name was created elsewhere meanwhile', async () => {
    current = { ...epsilon, spec: { ...epsilon.spec, name: 'fresh' } }
    open()
    await settle()
    await type(name(), 'fresh')
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    expect(target.querySelector('.say.warn')?.textContent).toContain('A stack named fresh was created elsewhere since you opened this.')
  })
})

describe('a stack of a kind', () => {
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
  } as unknown as Plan

  async function pickKind(value: string) {
    await type(cell('kind'), value)
  }

  it('is created from its kind\'s form, no tasks to list, sending only the params set', async () => {
    current = null
    open()
    await settle()
    expect(target.textContent).toContain('+ task')
    await pickKind('market-group')
    expect(target.textContent).not.toContain('+ task')
    expect(target.querySelector('.doc')?.textContent).toContain("One asset's hedger with its makers.")
    expect([...target.querySelectorAll('h2')].map(h => h.textContent)).toEqual(['hedger', 'makers'])

    await type(name(), 'chi')
    await type(cell('asset'), 'chi')
    await type(cell('hedger', 'slippage'), '0.0030')
    // Typed, and the same as its default: not sent.
    await type(cell('hedger', 'max_notional'), '5000')
    await type(cell('extra'), '{"a": 1}')

    // What a group that is sent must have is asked for on its cell, before the engine is.
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    expect(cell('hedger', 'market').getAttribute('aria-invalid')).toBe('true')
    await type(cell('hedger', 'market'), 'hl::CHI')

    writes = [{ json: { plan: invalid } }]
    await click('Review plan')
    expect(writesSent()[0]).toMatchObject({ method: 'PUT', path: '/stacks/chi' })
    expect(body()).toEqual({
      kind: 'market-group',
      params: { asset: 'chi', hedger: { market: { market: 'hl::CHI' }, slippage: '0.0030' }, extra: { a: 1 } },
      owner: null, labels: {}, description: null,
    })
    expect(label()).toBe('Review plan')
    // Each refusal on its cell; the one no cell holds, over the tables.
    expect(msg('hedger', 'market')).toBe('Field required')
    expect(target.querySelector('.stray')?.textContent).toContain('bogus: Extra inputs are not permitted')
    expect(cell('hedger', 'slippage').value).toBe('0.0030')
  })

  it('names a new stack after its asset until a name is typed', async () => {
    current = null
    open()
    await settle()
    await pickKind('market-group')
    await type(cell('asset'), 'bitcoin')
    expect(name().value).toBe('bitcoin')
    // An uncatalogued asset names it too.
    await type(cell('asset'), 'chi')
    expect(name().value).toBe('chi')

    await type(cell('hedger', 'market'), 'hl::CHI')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(writesSent()[0]).toMatchObject({ method: 'PUT', path: '/stacks/chi', body: { params: { asset: 'chi' } } })

    // A typed name stays, whatever the asset.
    await type(name(), 'chi-main')
    await type(cell('asset'), 'bitcoin')
    expect(name().value).toBe('chi-main')
  })

  it('drops a name it filled in when the kind changes, and leaves a typed one', async () => {
    current = null
    open()
    await settle()
    await pickKind('market-group')
    await type(cell('asset'), 'bitcoin')
    expect(name().value).toBe('bitcoin')
    await pickKind('tasks')
    expect(name().value).toBe('')

    await type(name(), 'mine')
    await pickKind('market-group')
    await type(cell('asset'), 'bitcoin')
    expect(name().value).toBe('mine')
  })

  it('asks for what must be filled in on its cell, before any plan', async () => {
    current = null
    open()
    await settle()
    await pickKind('market-group')
    await type(name(), 'chi')
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    expect(cell('asset').getAttribute('aria-invalid')).toBe('true')
    // A group that must be there is asked for what it must have too.
    expect(cell('hedger', 'market').getAttribute('aria-invalid')).toBe('true')
  })

  it('refuses JSON that does not parse before asking for a plan, in a list\'s item too', async () => {
    current = null
    open()
    await settle()
    await pickKind('market-group')
    await type(name(), 'chi')
    await type(cell('asset'), 'chi')
    await type(cell('hedger', 'market'), 'hl::CHI')
    await type(cell('extra'), '{"a": ')
    await click('Add one to makers')
    await type(cell('makers', 0, 'market'), 'hl::CHI')
    await type(cell('makers', 0, 'overrides'), '{"b": ')
    await click('Review plan')
    expect(writesSent()).toHaveLength(0)
    expect(msg('extra')).toBe('not valid JSON')
    expect(msg('makers', 0, 'overrides')).toBe('not valid JSON')
    expect(bar()).toContain('2 to fix')
  })

  it('drops what was typed for tasks when a kind is picked', async () => {
    current = null
    open()
    await settle()
    await addTask('book-feed')
    await type(cell('book-feed', 0, 'id'), 'chi')
    await type(cell('book-feed', 0, 'depth'), 'abc')
    await pickKind('market-group')
    await type(name(), 'chi')
    await type(cell('asset'), 'chi')
    await type(cell('hedger', 'market'), 'hl::CHI')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(target.querySelector('.ferr')).toBeNull()
    expect(writesSent()).toHaveLength(1)
    expect(body().kind).toBe('market-group')
  })

  it('loads the kind\'s form when starting again from a stack that became one of a kind', async () => {
    open({ name: 'demo-epsilon' })
    await settle()
    expect(calls.some(c => c.path === '/stack-kinds')).toBe(false)
    await click('Remove hedger 1')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    current = { ...epsilon, spec: { ...epsilon.spec, kind: 'market-group', params: { asset: 'epsilon' }, tasks: [] } }
    await click('Apply changes')
    await click('Start again from the stored stack')
    expect(target.textContent).not.toContain('Loading the market-group form')
    expect(cell('asset').value).toBe('epsilon')
  })

  it('is edited by its params, keeping what was stored', async () => {
    const params = { asset: 'epsilon', hedger: { market: 'hl::EPSILON' }, makers: [{ market: 'hl::EPSILON', quote: { size: '50' } }] }
    // Stored with a value at its default: what the edit does not touch is sent back as it is stored, that included.
    const stored = { ...params, extra: {} }
    current = { ...epsilon, spec: { ...epsilon.spec, kind: 'market-group', params: stored } }
    setStacks([current, ...all.filter(s => s !== epsilon)])
    open({ name: 'demo-epsilon' })
    await settle()
    expect(target.textContent).not.toContain('+ task')
    expect(target.querySelector('[data-k="kind"]')).toBeNull()
    expect(cell('asset').value).toBe('epsilon')
    expect(cell('makers', 0, 'quote', 'size').value).toBe('50')
    expect(label()).toBe('No changes')

    await type(cell('killed'), 'true')
    expect(label()).toBe('Review plan')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(body()).toEqual({
      kind: 'market-group',
      params: { ...stored, killed: true },
      owner: epsilon.spec.owner, labels: epsilon.spec.labels, description: epsilon.spec.description,
    })
  })

  it('keeps the params of a kind this engine lacks, sent as stored', async () => {
    const stored = { anything: [1, 2] }
    current = { ...epsilon, spec: { ...epsilon.spec, kind: 'gone-kind', params: stored } }
    setStacks([current, ...all.filter(s => s !== epsilon)])
    open({ name: 'demo-epsilon' })
    await settle()
    expect(target.textContent).toContain('No stack kind named gone-kind is registered on this engine')
    await about()
    await type(cell('owner'), 'ops')
    writes = [{ json: { plan: clearPlan } }]
    await click('Review plan')
    expect(body()).toMatchObject({ kind: 'gone-kind', params: stored, owner: 'ops' })
  })
})
