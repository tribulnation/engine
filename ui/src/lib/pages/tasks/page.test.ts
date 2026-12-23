// @vitest-environment jsdom
// The task list as the reader gets it: failures on top with one line of error, a healthy task as a mark and a
// name, the stopped ones behind one row, and every state of the list.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import TaskList from './TaskList.svelte'
import { loaded, processes, setStacks, setTasks, stacks, stacksLoaded } from '$lib/stores'
import { mount, settle } from '$lib/testing'
import type { Process, StackState, Task, TaskStatus } from '$lib/types'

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

function task(key: string, status: TaskStatus = 'running', more: Partial<Task> = {}): Task {
  const [process, id] = key.split('/')
  return {
    process, id, key, status, params: {}, attempt: 1, start: 1, stop_reason: null, error: null, traceback: null,
    started_at: '2026-12-21T17:20:00Z', stopped_at: null, ...more,
  }
}

const dogeFunding = {
  spec: { name: 'doge-funding', tasks: [{ process: 'funding-collector', id: 'doge', params: {} }], kind: null, params: null, owner: null, labels: {}, description: null },
  status: 'drifted', reason: null, drift: [], live: [], updated_at: '2026-12-21T17:20:30Z', applied_at: '2026-12-21T17:20:00Z', applied_by: 'ana',
} as StackState
const quote = { name: 'quote', restart: { on: 'error', delay: 2, max_attempts: 3, limit: null, backoff: 1, max_delay: null, reset_after: 60 } } as Process

let target: HTMLElement
let unmount: () => void = () => {}

function open(path = '/') {
  page.set({ url: new URL(path, 'http://engine'), params: {} })
  const m = mount(TaskList, {})
  target = m.target
  unmount = () => m.component.$destroy()
}

function engine() {
  setTasks(
    [
      task('watch/btc'), task('mid/sol', 'starting'),
      // Up again for twenty seconds after an error: it keeps failing, as far as anyone can tell.
      task('quote/sol', 'running', { attempt: 2, stop_reason: 'error', error: 'ValueError: bad price\n  in tick', started_at: '2026-12-21T17:21:40Z' }),
      // Restarted after an error too, and up for longer than its process asks before it counts as recovered.
      task('quote/btc', 'running', { attempt: 2, stop_reason: 'error', error: 'ValueError: bad price' }),
    ],
    [
      task('funding-collector/eth', 'error', { error: ERROR.replace('DOGE', 'ETH'), stopped_at: '2026-12-21T17:20:26Z' }),
      task('funding-collector/doge', 'error', { error: ERROR, stopped_at: '2026-12-21T17:20:29Z' }),
      task('dca/eth', 'stopped', { stopped_at: '2026-12-21T17:20:12Z' }),
    ],
  )
  processes.set([quote])
  setStacks([dogeFunding])
  loaded.set(true)
}

const rows = () => [...target.querySelectorAll<HTMLAnchorElement>('a.row')]
const said = (row: Element) => [...row.querySelectorAll(':scope > span')].map(s => s.textContent?.replace(/\s+/g, ' ').trim())
const marks = () => rows().map(r => r.querySelector('svg')?.getAttribute('aria-label'))

beforeEach(() => {
  vi.useFakeTimers({ now: Date.parse('2026-12-21T17:22:00Z'), toFake: ['Date'] })
  vi.mocked(goto).mockReset().mockImplementation(async url => page.set({ url: new URL(String(url), 'http://engine'), params: {} }))
})

afterEach(() => {
  unmount()
  unmount = () => {}
  target?.remove()
  vi.useRealTimers()
  setTasks([], [])
  processes.set([])
  stacks.set([])
  stacksLoaded.set(false)
  loaded.set(false)
})

describe('the task list', () => {
  // First: once the first data came, the page does not go back to waiting for it.
  it('holds the list\'s place until the engine has answered', async () => {
    open()
    await settle()
    expect(target.querySelector('[aria-busy="true"]')?.getAttribute('aria-label')).toBe('Loading tasks')
    expect(rows()).toEqual([])
  })

  it('puts failures on top with one line of error, and shows a healthy task as a mark and a name', async () => {
    engine()
    open()
    await settle()
    expect(rows().map(r => r.getAttribute('href'))).toEqual([
      '/tasks/funding-collector/doge', '/tasks/funding-collector/eth', '/tasks/quote/sol', '/tasks/mid/sol', '/tasks/quote/btc', '/tasks/watch/btc',
    ])
    // The error's first line, whole: what follows the colon is often the part that helps.
    expect(said(rows()[0])).toEqual(['funding-collector/doge', 'doge-funding', '1min ago', ERROR])
    expect(said(rows()[5])).toEqual(['watch/btc'])
    expect(marks()).toEqual(['failed', 'failed', 'restarting after errors', 'starting', 'running', 'running'])
  })

  it('puts a task that keeps restarting after errors with the failed ones, with its last error', async () => {
    engine()
    open()
    await settle()
    expect(said(rows()[2])).toEqual(['quote/sol', 'try 2 of 3', 'ValueError: bad price'])
    expect(said(rows()[3])).toEqual(['mid/sol', 'starting'])
    // One that came back and stayed up is a running task like any other.
    expect(said(rows()[4])).toEqual(['quote/btc'])
  })

  it('keeps the stopped ones behind one row, open by the address', async () => {
    engine()
    open()
    await settle()
    const more = target.querySelector<HTMLButtonElement>('button.row')!
    expect([more.textContent?.trim(), more.getAttribute('aria-expanded')]).toEqual(['1 stopped', 'false'])
    more.click()
    await settle()
    expect(get(page).url.search).toBe('?stopped=1')
    expect(more.getAttribute('aria-expanded')).toBe('true')
    expect(said(rows().at(-1)!)).toEqual(['dca/eth', 'stopped 1min ago'])
    expect(rows().at(-1)?.classList.contains('off')).toBe(true)
  })

  it('searches names, stacks and states, among the stopped ones too', async () => {
    engine()
    open('/?q=eth')
    await settle()
    expect(rows().map(r => r.querySelector('.name')?.textContent)).toEqual(['funding-collector/eth', 'dca/eth'])
    expect(target.querySelector('button.row')).toBeNull()
    unmount()
    target.remove()
    open('/?q=doge-funding failed')
    await settle()
    expect(rows().map(r => r.querySelector('.name')?.textContent)).toEqual(['funding-collector/doge'])
  })

  it('links to the form that starts a task', async () => {
    engine()
    open()
    await settle()
    expect([...target.querySelectorAll('a.btn')].map(a => [a.textContent, a.getAttribute('href')])).toEqual([['Start task', '/tasks/new']])
  })

  it('says why it is empty: no task yet, or a search that matches none', async () => {
    setTasks([], [])
    setStacks([])
    loaded.set(true)
    open()
    await settle()
    expect(target.textContent).toContain('No tasks yet')
    unmount()
    target.remove()

    engine()
    open('/?q=nothing-like-it')
    await settle()
    expect(target.textContent).toContain('No task matches “nothing-like-it”')
    ;[...target.querySelectorAll('button')].find(b => b.textContent === 'Clear')!.click()
    await settle()
    expect(rows().length).toBe(6)
  })
})
