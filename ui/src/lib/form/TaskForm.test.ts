// @vitest-environment jsdom
// Starting a task and editing one against a fake engine: what is sent, where a refusal lands, and what counts as a change.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import ProcessPick from './ProcessPick.svelte'
import TaskForm from './TaskForm.svelte'
import { health, loaded, processes, setStacks, setTasks } from '$lib/stores'
import { fakeEngine, settle } from '$lib/testing'
import type { Call, Reply } from '$lib/testing'
import type { Process, ProcessSchema, StackState, Task } from '$lib/types'
import { toasts } from '$lib/ui/toast'
import hedgerSchema from '$lib/fixtures/hedger-schema.json'
import { pathKey } from './model'

const realFetch = globalThis.fetch
const restart = { on: 'error', delay: 1, max_attempts: 5, limit: null, backoff: 1, max_delay: null }
const proc = (name: string, schema: unknown, description: string | null = null) =>
  ({ name, description, schema: schema as ProcessSchema, restart, requirements: [] }) as unknown as Process
const hedger = proc('hedger', hedgerSchema, 'Hedge the fills of the listed markets. More words follow.')
const feed = proc('book-feed', { type: 'object', properties: { depth: { type: 'integer', default: 10, title: 'Depth' } } })
const quoter = proc('quoter', {
  type: 'object',
  required: ['size', 'side'],
  properties: { size: { type: 'number', title: 'Size' }, side: { enum: ['buy', 'sell'], title: 'Side' } },
})
const task = (key: string, params: Record<string, unknown>, status = 'running') =>
  ({ key, process: key.split('/')[0], id: key.split('/')[1], status, params, attempt: 1, targets: [] }) as unknown as Task

let target: HTMLElement
let calls: Call[]

function open(props: { process: string, id?: string | null }, answer: (c: Call) => Reply = () => ({ json: {} }), live: Task[] = []) {
  calls = fakeEngine(answer)
  processes.set([hedger, feed, quoter])
  setTasks(live, [])
  loaded.set(true)
  target = document.createElement('div')
  document.body.appendChild(target)
  new TaskForm({ target, props, context: new Map([['refresh', async () => {}]]) })
}

afterEach(() => {
  target?.remove()
  globalThis.fetch = realFetch
  processes.set([])
  setTasks([], [])
  loaded.set(false)
  toasts.set([])
  vi.mocked(goto).mockClear()
})

const cell = (...path: (string | number)[]) => target.querySelector<HTMLTextAreaElement>(`[data-k="${pathKey(path)}"] textarea`)!
/** Type into a cell as a reader does: go there, type, leave. */
async function type(el: HTMLTextAreaElement | HTMLInputElement, value: string) {
  el.focus()
  el.value = value
  el.dispatchEvent(new Event('input', { bubbles: true }))
  await settle()
  el.blur()
  await settle()
}
const id = () => target.querySelector<HTMLInputElement>('input[aria-label="Task id"]')!
const primary = () => target.querySelector<HTMLButtonElement>('[data-form-bar] .btn.primary')!
const bar = () => target.querySelector('[data-form-bar]')!.textContent!.replace(/\s+/g, ' ').trim()
const posts = () => calls.filter(c => c.method === 'POST')
/** The params with a row in sight, in order. */
const shown = () => [...target.querySelectorAll('.row .nm')].map(n => n.textContent)
const invalid = () => [...target.querySelectorAll('[aria-invalid="true"]')].map(e => e.getAttribute('aria-label'))

describe('picking a process', () => {
  it('lists the processes by name alone, each a link to its form', async () => {
    processes.set([hedger, feed, quoter])
    loaded.set(true)
    target = document.createElement('div')
    document.body.appendChild(target)
    new ProcessPick({ target })
    await settle()
    expect(target.querySelector('select')).toBeNull()
    const rows = [...target.querySelectorAll<HTMLAnchorElement>('[data-process]')]
    // By name and named as written, as the Processes page lists them.
    expect(rows.map(r => r.dataset.process)).toEqual(['book-feed', 'hedger', 'quoter'])
    // The name is the row: what it does is one hover away, not a second line under each.
    expect(rows[1].textContent!.trim()).toBe('hedger')
    expect(rows[1].title).toBe('Hedge the fills of the listed markets.')
    expect(rows[0].hasAttribute('title')).toBe(false)
    expect(rows[1].getAttribute('href')).toBe('/tasks/new?process=hedger')
    // A few processes need no filter: the first of them has the focus.
    expect(target.querySelector('input')).toBeNull()
    expect(document.activeElement).toBe(rows[0])
  })

  it('opens on its filter when there are many, narrows by name, and Enter takes the first match', async () => {
    const many = ['alpha', 'beta', 'gamma', 'delta', 'epsilon', 'zeta', 'eta'].map(n => proc(n, {}, `Does ${n} things.`))
    processes.set([hedger, feed, ...many])
    loaded.set(true)
    target = document.createElement('div')
    document.body.appendChild(target)
    new ProcessPick({ target })
    await settle()
    const filter = target.querySelector<HTMLInputElement>('input')!
    expect(document.activeElement).toBe(filter)
    const names = () => [...target.querySelectorAll<HTMLAnchorElement>('[data-process]')].map(r => r.dataset.process)
    expect(names()).toHaveLength(9)
    filter.value = 'hedg'
    filter.dispatchEvent(new Event('input', { bubbles: true }))
    await settle()
    expect(names()).toEqual(['hedger'])
    // What is not in sight does not answer: the names are all there is.
    filter.value = 'fills'
    filter.dispatchEvent(new Event('input', { bubbles: true }))
    await settle()
    expect(names()).toEqual([])
    filter.value = 'eta'
    filter.dispatchEvent(new Event('input', { bubbles: true }))
    await settle()
    expect(names()).toEqual(['beta', 'eta', 'zeta'])
    let went = ''
    target.querySelector<HTMLAnchorElement>('[data-process="beta"]')!.addEventListener('click', e => { e.preventDefault(); went = 'beta' })
    filter.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
    expect(went).toBe('beta')
  })
})

describe('starting a task', () => {
  it('shows what the process does, what must be filled in, and the rest behind one line', async () => {
    open({ process: 'hedger' })
    await settle()
    expect(target.querySelector('h1')!.textContent!.replace(/\s+/g, ' ').trim()).toBe('start hedger/')
    expect(target.textContent).toContain('More words follow.')
    // A long table shows what must be filled in; a list of objects is a table of its own.
    expect(shown()).toEqual(['listen'])
    expect(target.querySelector('.fold')!.textContent!.trim()).toBe('+ 12 at default')
    expect([...target.querySelectorAll('h2')].map(h => h.textContent)).toEqual(['hedges'])
    expect(cell('listen').placeholder).toBe('required')
    target.querySelector<HTMLButtonElement>('.fold')!.click()
    await settle()
    expect(shown()).toHaveLength(13)
    expect(target.querySelector('.fold')!.textContent!.trim()).toBe('only what is set')
  })

  it('sends every param as before, the defaults included, and opens the new task', async () => {
    open({ process: 'book-feed' })
    await settle()
    // A default shows in its cell, in grey: it is what is sent.
    expect(cell('depth').value).toBe('10')
    expect(cell('depth').closest('.cell')!.classList.contains('quiet')).toBe(true)
    await type(id(), 'btc')
    expect(primary().textContent!.trim()).toBe('Start')
    primary().click()
    await settle()
    expect(posts()).toHaveLength(1)
    expect(posts()[0]).toMatchObject({ path: '/task/book-feed/btc', body: { params: { depth: 10 } } })
    expect(goto).toHaveBeenCalledWith('/tasks/book-feed/btc', { replaceState: true })
  })

  it('sends what is typed in place of a default, and a cleared cell not at all', async () => {
    open({ process: 'book-feed' })
    await settle()
    await type(id(), 'btc')
    await type(cell('depth'), '')
    expect(cell('depth').placeholder).toBe('10')
    primary().click()
    await settle()
    expect(posts()[0].body).toEqual({ params: {} })
  })

  it('marks everything that is missing at once and sends nothing', async () => {
    open({ process: 'quoter' })
    await settle()
    // Nothing is marked before the first try.
    expect(invalid()).toEqual([])
    primary().click()
    await settle()
    expect(posts()).toEqual([])
    expect(invalid()).toEqual(['Task id', 'size', 'side'])
    // What is wrong with the id is said under it, in the title.
    expect(target.querySelector('.terr')!.textContent).toBe('Give the task an id.')
    expect(target.querySelector('.ferr')).toBeNull()
    // The missing id counts with the cells.
    expect(bar()).toContain('3 to fix')
    // Filling one in clears its own mark only.
    await type(cell('size'), '5')
    expect(invalid()).toEqual(['Task id', 'side'])
    expect(bar()).toContain('2 to fix')
  })

  it('says text that is no value is wrong once the cell is left, and sends nothing', async () => {
    open({ process: 'quoter' })
    await settle()
    await type(id(), 'btc')
    await type(cell('size'), 'abc')
    await type(cell('side'), 'buy')
    expect(cell('size').value).toBe('abc')
    expect(cell('size').closest('.cell')!.querySelector('.msg')!.textContent).toBe('a number, like 1000 or 0.5')
    primary().click()
    await settle()
    expect(posts()).toEqual([])
    await type(cell('size'), '5')
    primary().click()
    await settle()
    expect(posts()[0]).toMatchObject({ path: '/task/quoter/btc', body: { params: { size: 5, side: 'buy' } } })
  })

  it('keeps what was typed when the engine refuses, with the refusal on its cell', async () => {
    open({ process: 'book-feed' }, c => c.method === 'POST'
      ? { status: 422, json: { detail: [{ type: 'int', loc: ['depth'], msg: 'Input should be less than 50', input: 99 }] } }
      : { json: {} })
    await settle()
    await type(id(), 'btc')
    await type(cell('depth'), '99')
    primary().click()
    await settle()
    expect(goto).not.toHaveBeenCalled()
    expect(shown()).toEqual(['depth'])
    expect(cell('depth').closest('.cell')!.querySelector('.msg')!.textContent).toContain('Input should be less than 50')
    expect(cell('depth').value).toBe('99')
    expect(id().value).toBe('btc')
    // Editing the cell takes the engine's word off it.
    await type(cell('depth'), '20')
    expect(cell('depth').closest('.cell')!.querySelector('.msg')).toBeNull()
  })

  it('puts on its cell a refusal the engine words by the whole request', async () => {
    open({ process: 'book-feed' }, c => c.method === 'POST'
      ? { status: 422, json: { detail: [{ type: 'int', loc: ['body', 'params', 'depth'], msg: 'Input should be a valid integer', input: 'x' }] } }
      : { json: {} })
    await settle()
    await type(id(), 'btc')
    primary().click()
    await settle()
    expect(cell('depth').closest('.cell')!.querySelector('.msg')!.textContent).toContain('Input should be a valid integer')
    expect(target.querySelector('.ferr')).toBeNull()
  })

  it('refuses an id that is no name in an address', async () => {
    open({ process: 'book-feed' })
    await settle()
    await type(id(), '..')
    primary().click()
    await settle()
    expect(posts()).toEqual([])
    expect(target.querySelector('.terr')!.textContent).toBe('An id cannot be "." or "..".')
  })

  it('says in the bar what the engine refuses that no cell holds', async () => {
    open({ process: 'book-feed' }, c => c.method === 'POST'
      ? { status: 422, json: { detail: [{ type: 'extra_forbidden', loc: ['bogus'], msg: 'Extra inputs are not permitted' }] } }
      : { json: {} })
    await settle()
    await type(id(), 'btc')
    primary().click()
    await settle()
    expect(target.querySelector('.ferr')!.textContent).toContain('Extra inputs are not permitted')
  })

  it('refuses the id of a task that is there, and says a stopped one starts again', async () => {
    open({ process: 'book-feed' }, undefined, [task('book-feed/btc', { depth: 10 }), task('book-feed/eth', { depth: 10 }, 'stopped')])
    await settle()
    await type(id(), 'btc')
    primary().click()
    await settle()
    expect(posts()).toEqual([])
    expect(target.querySelector('.terr')!.textContent).toBe('book-feed/btc is already there. Pick another id.')
    await type(id(), 'eth')
    expect(bar()).toContain('book-feed/eth is stopped: this starts it again')
    primary().click()
    await settle()
    expect(posts()[0].path).toBe('/task/book-feed/eth')
  })

  it('says so for a process the engine does not have', async () => {
    open({ process: 'nope' })
    await settle()
    expect(target.textContent).toContain('No process named nope is registered on this engine.')
  })
})

describe('editing a task', () => {
  it('saves only once something changed, with what it was beside it', async () => {
    open({ process: 'book-feed', id: 'btc' }, undefined, [task('book-feed/btc', { depth: 10 })])
    await settle()
    expect(target.querySelector('h1')!.textContent!.replace(/\s+/g, ' ').trim()).toBe('edit book-feed/btc')
    expect(target.querySelector('input[aria-label="Task id"]')).toBeNull()
    expect(primary().textContent!.trim()).toBe('No changes')
    expect(primary().getAttribute('aria-disabled')).toBe('true')
    primary().click()
    await settle()
    expect(posts()).toEqual([])

    await type(cell('depth'), '25')
    expect(primary().textContent!.trim()).toBe('Restart with 1 change')
    expect(primary().getAttribute('aria-disabled')).toBeNull()
    expect(bar()).toContain('1 change')
    const was = target.querySelector<HTMLButtonElement>('.cell .was')!
    expect(was.textContent).toBe('10')
    // Typing the old value back is no change.
    await type(cell('depth'), '10')
    expect(primary().getAttribute('aria-disabled')).toBe('true')
    expect(target.querySelector('.cell .was')).toBeNull()
    await type(cell('depth'), '25')
    primary().click()
    await settle()
    expect(posts()).toHaveLength(1)
    expect(posts()[0]).toMatchObject({ path: '/task/book-feed/btc/restart', body: { params: { depth: 25 } } })
    expect(goto).toHaveBeenCalledWith('/tasks/book-feed/btc', { replaceState: true })
    expect(get(toasts).map(t => t.message)).toEqual(['Restarted book-feed/btc with depth 10 → 25'])
  })

  it('follows a restart made elsewhere: what was not touched reads as the task has it now, and is sent so', async () => {
    const hedge = (params: Record<string, unknown>) => task('quoter/btc', params)
    open({ process: 'quoter', id: 'btc' }, undefined, [hedge({ size: 1, side: 'buy' })])
    await settle()
    await type(cell('size'), '3')
    // Someone else restarts it with the other side while this form is open.
    setTasks([hedge({ size: 1, side: 'sell' })], [])
    await settle()
    expect(cell('side').value).toBe('sell')
    expect(cell('size').value).toBe('3')
    expect(primary().textContent!.trim()).toBe('Restart with 1 change')
    primary().click()
    await settle()
    // Their change is not undone by ours.
    expect(posts()[0]).toMatchObject({ path: '/task/quoter/btc/restart', body: { params: { size: 3, side: 'sell' } } })
  })

  it('names what is to fix on its button when that is all that was typed, and goes there', async () => {
    open({ process: 'book-feed', id: 'btc' }, undefined, [task('book-feed/btc', { depth: 10 })])
    await settle()
    await type(cell('depth'), 'abc')
    // Not "No changes": something was typed, and it is no value.
    expect(primary().textContent!.trim()).toBe('1 to fix')
    expect(primary().getAttribute('aria-disabled')).toBeNull()
    // Said once: the count is on the button, not beside it too.
    expect(target.querySelector('[data-form-bar] .tog.bad')).toBeNull()
    primary().click()
    await settle()
    expect(posts()).toEqual([])
    expect(document.activeElement).toBe(cell('depth'))
    // With a change that can be sent the button sends, and the count is beside it.
    await type(cell('depth'), '25')
    expect(primary().textContent!.trim()).toBe('Restart with 1 change')
  })

  it('says that a restart with other params takes the task out of its stack\'s hands, with the way to edit the stack', async () => {
    const stack = { spec: { name: 'feeds', tasks: [{ process: 'book-feed', id: 'btc', params: { depth: 10 } }], labels: {} }, status: 'applied', reason: null, drift: [], live: [] } as unknown as StackState
    setStacks([stack])
    open({ process: 'book-feed', id: 'btc' }, undefined, [task('book-feed/btc', { depth: 10 })])
    await settle()
    const line = target.querySelector('[data-form-bar] .loose')!
    expect(line.textContent!.replace(/\s+/g, ' ').trim()).toBe('feeds will no longer be kept as declared, until you apply it again. Edit the stack instead')
    expect(line.querySelector('a')!.getAttribute('href')).toBe('/stacks/feeds/edit?task=book-feed%2Fbtc')
    setStacks([])
    await settle()
    // A task no stack declares has no such line.
    expect(target.querySelector('[data-form-bar] .loose')).toBeNull()
  })

  it('sends nothing while the page has lost the engine', async () => {
    open({ process: 'book-feed', id: 'btc' }, undefined, [task('book-feed/btc', { depth: 10 })])
    await settle()
    await type(cell('depth'), '25')
    health.set({ status: 'offline' })
    await settle()
    expect(primary().getAttribute('aria-disabled')).toBe('true')
    primary().click()
    await settle()
    expect(posts()).toEqual([])
    health.set({ status: 'unknown' })
  })

  it('puts a value back with a click on what it was, and discards every change at once, with undo', async () => {
    open({ process: 'book-feed', id: 'btc' }, undefined, [task('book-feed/btc', { depth: 10 })])
    await settle()
    await type(cell('depth'), '25')
    // Tab goes from value to value: what a cell was is no stop on the way.
    expect(target.querySelector<HTMLButtonElement>('.cell .was')!.tabIndex).toBe(-1)
    target.querySelector<HTMLButtonElement>('.cell .was')!.click()
    await settle()
    expect(cell('depth').value).toBe('10')
    // The focus stays on the cell.
    expect(document.activeElement).toBe(cell('depth'))
    expect(primary().textContent!.trim()).toBe('No changes')

    await type(cell('depth'), '30')
    const discard = [...target.querySelectorAll<HTMLButtonElement>('[data-form-bar] .btn')].find(b => b.textContent === 'Discard')!
    discard.click()
    await settle()
    expect(cell('depth').value).toBe('10')
    // The way back is where Discard was, with the focus: no toast over the bar's buttons.
    expect(get(toasts)).toEqual([])
    const back = target.querySelector<HTMLButtonElement>('[data-form-bar] [data-restore]')!
    expect(back.textContent).toBe('undo discard')
    expect(document.activeElement).toBe(back)
    back.click()
    await settle()
    expect(cell('depth').value).toBe('30')
    expect(target.querySelector('[data-restore]')).toBeNull()
  })

  it('shows what the task has set, the rest behind one line', async () => {
    open({ process: 'hedger', id: 'btc' }, undefined, [task('hedger/btc', { listen: [], hedges: [], slippage: '0.002', rounds: 2 })])
    await settle()
    // rounds is at its default (2): with the other defaults.
    expect(shown()).toEqual(['listen', 'slippage'])
    expect(target.querySelector('.fold')!.textContent!.trim()).toBe('+ 11 at default')
  })

  it('shows exactly what is sent as JSON, with what differs from what is there', async () => {
    open({ process: 'book-feed', id: 'btc' }, undefined, [task('book-feed/btc', { depth: 10 })])
    await settle()
    await type(cell('depth'), '25')
    const json = [...target.querySelectorAll<HTMLButtonElement>('[data-form-bar] .tog')].find(b => b.textContent === 'json')!
    json.click()
    await settle()
    const pre = target.querySelector('pre.json')!
    expect(pre.querySelector('.del')!.textContent!.trim()).toBe('"depth": 10')
    expect(pre.querySelector('.add')!.textContent!.trim()).toBe('"depth": 25')
    expect(JSON.parse([...pre.querySelectorAll('span:not(.del)')].map(s => s.textContent).join(''))).toEqual({ depth: 25 })
  })

  it('says so for a task that is not there', async () => {
    open({ process: 'book-feed', id: 'gone' })
    await settle()
    expect(target.textContent).toContain('There is no task book-feed/gone.')
  })
})
