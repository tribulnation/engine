// @vitest-environment jsdom
// A task's page as the reader gets it, in each state: running, failed, stopped, not found; what its buttons ask
// for, and where a refusal shows.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import TaskPage from './TaskPage.svelte'
import { health, loaded, openTask, processes, setStacks, setTasks, stacks, stacksLoaded } from '$lib/stores'
import { taskAction, taskFailed } from '$lib/taskActions'
import { fakeEngine, mount, settle } from '$lib/testing'
import type { Call } from '$lib/testing'
import type { Health, Process, StackState, Task, TaskStatus } from '$lib/types'

// The open page, as the router would hold it.
const page = vi.hoisted(() => {
  type Page = { url: URL, params: Record<string, string> }
  let value: Page = { url: new URL('http://engine/'), params: {} }
  const subs = new Set<(v: Page) => void>()
  return {
    subscribe(fn: (v: Page) => void) {
      subs.add(fn)
      fn(value)
      return () => { subs.delete(fn) }
    },
    set(v: Page) {
      value = v
      subs.forEach(fn => fn(v))
    },
  }
})
vi.mock('$app/stores', () => ({ page }))

const ERROR = 'RuntimeError: funding history for kraken:perp:DOGE is incomplete: the venue returned 2 of 8 settlements'
const TRACEBACK = 'Traceback (most recent call last):\n  File "ops.py", line 38, in run\nRuntimeError: funding history is incomplete'

function task(key: string, status: TaskStatus = 'running', more: Partial<Task> = {}): Task {
  const [process, id] = key.split('/')
  return {
    process, id, key, status, params: { market: 'hl:perp:SOL' }, attempt: 1, start: 1, stop_reason: null, error: null, traceback: null,
    started_at: '2026-12-21T16:26:00Z', stopped_at: null, ...more,
  }
}

const restart = { on: 'error', delay: 2, max_attempts: 3, limit: null, backoff: 1, max_delay: null, reset_after: 60 }
const schema = { type: 'object', properties: { market: { type: 'string' }, qty: { type: 'number', default: 0.01 } } }
const proc = (name: string, states: string[] = []) => ({ name, restart, schema, states: states.map(s => ({ name: s, ui: true })), streams: [], requirements: [] }) as unknown as Process

const solPair = {
  spec: { name: 'sol-pair', tasks: [{ process: 'quote', id: 'sol', params: {} }], kind: null, params: null, owner: null, labels: {}, description: null },
  status: 'applied', reason: null, drift: [], live: [], updated_at: '2026-12-21T17:20:30Z', applied_at: '2026-12-21T17:20:00Z', applied_by: 'ana',
} as StackState

const mid = task('mid/sol')
const quote = { ...task('quote/sol', 'running', { attempt: 2, stop_reason: 'error', error: 'ValueError: bad price', started_at: '2026-12-21T17:21:40Z' }), targets: [{ requirement: 'mid', id: 'sol', key: 'mid/sol' }] } as Task
const failed = task('funding-collector/doge', 'error', { attempt: 3, error: ERROR, traceback: TRACEBACK, stopped_at: '2026-12-21T17:20:29Z' })
const ended = task('dca/eth', 'stopped', { stopped_at: '2026-12-21T17:20:12Z' })

const realFetch = globalThis.fetch
let target: HTMLElement
let unmount: () => void = () => {}

async function open(key: string, path = '') {
  page.set({ url: new URL(`/tasks/${key}${path}`, 'http://engine'), params: {} })
  openTask(key)
  const m = mount(TaskPage, { key })
  target = m.target
  unmount = () => m.component.$destroy()
  await settle()
}

let calls: Call[] = []
const meta = () => target.querySelector('.meta')?.textContent?.replace(/\s+/g, ' ').trim()
const buttons = () => [...target.querySelectorAll<HTMLButtonElement>('header .acts > button.btn')]
const tabs = () => [...target.querySelectorAll('[role="tab"]')].map(t => t.textContent?.trim())
async function menu() {
  target.querySelector<HTMLButtonElement>('header button[aria-haspopup="menu"]')!.click()
  await settle()
  return [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')]
}

beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse('2026-12-21T17:22:00Z'), toFake: ['Date'] })
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.mocked(goto).mockReset().mockImplementation(async url => page.set({ url: new URL(String(url), 'http://engine'), params: {} }))
  const all = [mid, quote, failed, ended]
  calls = fakeEngine(c => {
    const t = all.find(x => c.path === `/task/${x.key}`)
    if (t) return { json: t }
    return c.path.startsWith('/task/') && !c.path.includes('/', 6 + c.path.slice(6).indexOf('/') + 1) ? { status: 404, json: { detail: 'no such task' } } : { json: [] }
  })
  setTasks([mid, quote], [failed, ended])
  processes.set([proc('mid', ['price']), proc('quote'), proc('funding-collector'), proc('dca')])
  setStacks([solPair])
  loaded.set(true)
})

afterEach(() => {
  unmount()
  unmount = () => {}
  target?.remove()
  document.querySelectorAll('[role="menu"]').forEach(m => m.remove())
  vi.useRealTimers()
  vi.unstubAllGlobals()
  globalThis.fetch = realFetch
  openTask(null)
  taskAction.set(null)
  taskFailed.set({})
  setTasks([], [])
  processes.set([])
  stacks.set([])
  stacksLoaded.set(false)
  loaded.set(false)
})

describe('a task\'s page', () => {
  it('says of a running task how long it has run and what requires it, and offers Restart and Stop', async () => {
    await open('mid/sol')
    expect(target.querySelector('h1')?.textContent?.trim()).toBe('mid/sol')
    expect(target.querySelector('header svg')?.getAttribute('aria-label')).toBe('running')
    expect(meta()).toBe('running 56 min · required by quote/sol')
    expect(target.querySelector('.meta a')?.getAttribute('href')).toBe('/tasks/quote/sol')
    expect(buttons().map(b => b.textContent?.trim())).toEqual(['Restart', 'Stop'])
    expect(tabs()).toEqual(['Logs', 'Params', 'State'])
    buttons()[1].click()
    expect(get(taskAction)).toEqual({ kind: 'stop', key: 'mid/sol' })
  })

  it('says a task keeps restarting after errors, with its last error, and which stack declares it', async () => {
    await open('quote/sol')
    expect(target.querySelector('header svg')?.getAttribute('aria-label')).toBe('restarting after errors')
    expect(meta()).toBe('running 20 s, try 2 of 3 · sol-pair')
    expect(target.querySelector('.err-text')?.textContent).toBe('ValueError: bad price')
    // Its process shows no State.
    expect(tabs()).toEqual(['Logs', 'Params'])
  })

  it('shows a failed task\'s error in full, the traceback behind a disclosure, and one way on', async () => {
    await open('funding-collector/doge')
    expect(meta()).toBe('failed after 3 of 3 tries, 1min ago')
    expect(target.querySelector('.err-text')?.textContent).toBe(ERROR)
    const details = target.querySelector<HTMLDetailsElement>('.err details')!
    expect([details.open, details.querySelector('pre')?.textContent]).toEqual([false, TRACEBACK])
    expect(buttons().map(b => b.textContent?.trim())).toEqual(['Start'])
    buttons()[0].click()
    expect(get(taskAction)).toEqual({ kind: 'restart', key: 'funding-collector/doge' })
  })

  it('copies the error with its traceback', async () => {
    const writeText = vi.fn(async () => {})
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    await open('funding-collector/doge')
    target.querySelector<HTMLButtonElement>('button[aria-label="Copy the error"]')!.click()
    await settle()
    expect(writeText).toHaveBeenCalledWith(`${ERROR}\n\n${TRACEBACK}`)
  })

  it('says how and when a stopped task stopped', async () => {
    await open('dca/eth')
    expect(target.querySelector('header svg')?.getAttribute('aria-label')).toBe('stopped')
    expect(meta()).toMatch(/^(stopped|ended on its own) 1min ago$/)
    expect(target.querySelector('.err')).toBeNull()
    expect(buttons().map(b => b.textContent?.trim())).toEqual(['Start'])
  })

  it('keeps every other action one click away: the form, the activity, its process, clearing and deleting', async () => {
    await open('mid/sol')
    const items = await menu()
    expect(items.map(i => [i.textContent?.trim(), i.getAttribute('href')])).toEqual([
      ['Edit params', '/tasks/mid/sol/edit'], ['Activity', '/activity?q=mid%2Fsol'], ['Process mid', '/processes/mid'],
      ['Clear logs and restart', null], ['Delete', null],
    ])
    items[4].click()
    expect(get(taskAction)).toEqual({ kind: 'delete', key: 'mid/sol' })
  })

  it('offers to kill a task without its shutdown on a simulator, and nowhere else', async () => {
    health.set({ status: 'ok', sim: true } as Health)
    await open('mid/sol')
    const items = await menu()
    expect(items.map(i => i.textContent?.trim())).toEqual(['Edit params', 'Activity', 'Process mid', 'Kill and restart', 'Kill, stays down', 'Clear logs and restart', 'Delete'])
    // Nothing is killed from the menu itself: the layout's TaskActions asks first, as for a stop.
    items[4].click()
    await settle()
    expect(get(taskAction)).toEqual({ kind: 'killdown', key: 'mid/sol' })
    expect(calls.filter(c => c.method === 'POST')).toEqual([])
    items[3].click()
    expect(get(taskAction)).toEqual({ kind: 'kill', key: 'mid/sol' })
    health.set({ status: 'unknown' })
  })

  it('takes no write while the page has lost the engine', async () => {
    await open('mid/sol')
    expect(buttons().map(b => b.disabled)).toEqual([false, false])
    health.set({ status: 'offline' })
    await settle()
    expect(buttons().map(b => b.disabled)).toEqual([true, true])
    const items = await menu()
    expect(items.filter(i => i.textContent?.trim() === 'Delete' || i.textContent?.trim() === 'Clear logs and restart').map(i => (i as HTMLButtonElement).disabled)).toEqual([true, true])
    health.set({ status: 'unknown' })
  })

  it('edits a stack\'s task in the stack\'s form, from the menu and from Params', async () => {
    await open('quote/sol', '?tab=params')
    // On the task's own column of that form.
    expect((await menu())[0].getAttribute('href')).toBe('/stacks/sol-pair/edit?task=quote%2Fsol')
    const edit = target.querySelector('[role="tabpanel"] a.btn')!
    expect([edit.textContent, edit.getAttribute('href')]).toEqual(['Edit in its stack', '/stacks/sol-pair/edit?task=quote%2Fsol'])
  })

  it('lists the params as stored, the defaults marked', async () => {
    await open('mid/sol', '?tab=params')
    expect([...target.querySelectorAll('dl > div')].map(d => [d.querySelector('dt')?.textContent, d.querySelector('dd')?.textContent, d.querySelector('dd')?.classList.contains('dflt')]))
      .toEqual([['market', 'hl:perp:SOL', false], ['qty', '0.01', true]])
    expect(target.querySelector('[role="tabpanel"] a.btn')?.getAttribute('href')).toBe('/tasks/mid/sol/edit')
  })

  it('shows a refusal under the name, with what to start first', async () => {
    await open('quote/sol')
    taskFailed.set({ 'quote/sol': { kind: 'restart', message: 'quote/sol requires mid/sol.', missing: ['mid/sol'] } })
    await settle()
    expect(target.querySelector('[role="alert"]')?.textContent).toBe('Could not restart: quote/sol requires mid/sol. Start these first: mid/sol.')
  })

  it('says so when the engine has no such task, with the way back and a way to start one', async () => {
    await open('mid/nope')
    expect(meta()).toBe('No such task. It may have been deleted.')
    expect([...target.querySelectorAll('header a.btn')].map(a => [a.textContent, a.getAttribute('href')])).toEqual([['All tasks', '/tasks'], ['Start task', '/tasks/new?process=mid']])
    expect(target.querySelector('[role="tablist"]')).toBeNull()
  })

  it('says the same of a task that was deleted, which the engine still answers for as a stopped one', async () => {
    // Its stored tasks no longer list it: that is what says it is gone.
    calls = fakeEngine(c => c.path === '/task/mid/gone' ? { json: task('mid/gone', 'stopped') } : { json: [] })
    await open('mid/gone')
    expect(calls.some(c => c.path === '/tasks/history')).toBe(true)
    expect(meta()).toBe('No such task. It may have been deleted.')
    expect(target.querySelector('[role="tablist"]')).toBeNull()
  })
})
