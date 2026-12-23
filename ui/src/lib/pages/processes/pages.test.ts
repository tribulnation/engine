// @vitest-environment jsdom
// Processes as the reader gets them: the list, a process's page and the Requirements tab, in each of their states.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import List from '../../../routes/processes/+page.svelte'
import Process from '../../../routes/processes/[name]/+page.svelte'
import { fixtureTasks } from '$lib/graph.fixture'
import fixture from '$lib/graph.fixture.json'
import { histTasks, liveTasks, loaded, processes, setTasks } from '$lib/stores'
import { mount, settle } from '$lib/testing'
import type { Process as Proc, ProcessGraph, Task } from '$lib/types'

// The open page, as the router would hold it.
const page = vi.hoisted(() => {
  type Page = { url: URL, params: Record<string, string> }
  let value: Page = { url: new URL('http://engine/processes'), params: {} }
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

// The `?mock=1` fixture: three strategies on an allocator that requires books, orders, venues and accounts.
const procs = (fixture as unknown as ProcessGraph).processes.map((declaration): Proc => ({
  name: declaration.name, description: declaration.doc, restart: declaration.restart, class_name: declaration.type, module: 'procs',
  schema: { type: 'object', properties: Object.fromEntries(declaration.params.map(p => [p.name, p.schema])), required: declaration.params.filter(p => p.required).map(p => p.name) },
  requirements: [], states: [], streams: [], rpcs: [], declaration,
}))
const failed = (key: string): Task => ({
  ...fixtureTasks[0], process: key.split('/')[0], id: key.split('/')[1], key, status: 'error', attempt: 3, targets: undefined,
  error: 'RuntimeError: the venue rejected the order', stop_reason: 'error',
})

let target: HTMLElement
let unmount: () => void = () => {}

function open(path: string, name?: string) {
  page.set({ url: new URL(path, 'http://engine'), params: name ? { name } : {} })
  const m = mount(name ? Process : List, {})
  target = m.target
  unmount = () => m.component.$destroy()
}

const text = (sel: string) => [...target.querySelectorAll(sel)].map(e => e.textContent?.trim().replace(/\s+/g, ' '))
const all = () => target.textContent?.replace(/\s+/g, ' ') ?? ''

beforeEach(() => {
  // jsdom lays nothing out, so it has no ResizeObserver; the graph's canvas and the tabs measure with it.
  vi.stubGlobal('ResizeObserver', class { constructor(private seen: () => void) {} observe() { this.seen() } disconnect() {} })
  vi.mocked(goto).mockReset().mockImplementation(async url => page.set({ url: new URL(String(url), 'http://engine'), params: get(page).params }))
  processes.set(procs)
  setTasks(fixtureTasks, [failed('grid/eth'), failed('grid/sol')])
})

afterEach(() => {
  unmount()
  unmount = () => {}
  target?.remove()
  vi.unstubAllGlobals()
  processes.set([])
  liveTasks.set([])
  histTasks.set([])
  loaded.set(false)
})

const row = (name: string) => [...target.querySelectorAll('a.row')].find(r => r.querySelector('.name')?.textContent?.trim() === name)!
const facts = () => Object.fromEntries([...target.querySelectorAll('dl > div')].map(d => [d.querySelector('dt')!.textContent!.trim(), d.querySelector('dd')!.textContent!.trim().replace(/\s+/g, ' ')]))

describe('the Processes list', () => {
  it('lists every process by name, each a link to its page, with how many of its tasks run and failed', async () => {
    open('/processes')
    await settle()
    expect(text('a.row .name')).toEqual([...procs.map(p => p.name)].sort())
    expect(row('grid').getAttribute('href')).toBe('/processes/grid')
    expect(row('grid').querySelector('.when')?.textContent?.replace(/\s+/g, ' ').trim()).toBe('2 failed · 1 running')
    expect(row('grid').querySelector('.mark')?.textContent).toContain('2 failed')
    expect(row('account').querySelector('.when')?.textContent?.trim()).toBe('3 running')
  })

  it('says one thing a row: no sentence, no button', async () => {
    open('/processes')
    await settle()
    expect(row('grid').querySelectorAll('button, .why').length).toBe(0)
    expect(target.querySelectorAll('li button').length).toBe(0)
  })

  it('says so when the search matches nothing, and clears it', async () => {
    open('/processes?q=zzz')
    await settle()
    expect(target.querySelectorAll('a.row').length).toBe(0)
    expect(all()).toContain('No process matches “zzz”')
    ;[...target.querySelectorAll('button')].find(b => b.textContent?.trim() === 'Clear')!.click()
    await settle()
    expect(target.querySelectorAll('a.row').length).toBe(procs.length)
  })

  it('tells a manager without processes from one that has not answered yet', async () => {
    loaded.set(false)
    open('/processes')
    await settle()
    expect(target.querySelector('[aria-busy="true"], .skeleton, [role="status"]')).not.toBeNull()
    expect(all()).not.toContain('No process is registered')
    processes.set([])
    loaded.set(true)
    await settle()
    expect(all()).toContain('No process is registered')
  })
})

describe('a process\'s page', () => {
  it('opens on its name, its one line, Start task and its tasks', async () => {
    open('/processes/allocator', 'allocator')
    await settle()
    expect(text('h1')[0]).toBe('allocator')
    expect(text('.meta')[0]).toMatch(/\.$/)
    expect(text('.meta')[0]!.split('. ').length).toBe(1)
    expect([...target.querySelectorAll('.acts a')].map(a => [a.textContent?.trim(), a.getAttribute('href')])).toEqual([['Start task', '/tasks/new?process=allocator']])
    expect(text('[role="tab"]')).toEqual(['Tasks', 'Params', 'About'])
    expect([...target.querySelectorAll('a.row')].map(a => a.getAttribute('href'))).toContain('/tasks/allocator/btc')
    expect(target.querySelector('dl')).toBeNull()
  })

  it('lists its failed tasks with the reason, each a link to the task', async () => {
    open('/processes/grid', 'grid')
    await settle()
    const bad = [...target.querySelectorAll('a.row')].filter(a => a.querySelector('.why.bad'))
    expect(bad.map(a => a.getAttribute('href'))).toEqual(['/tasks/grid/eth', '/tasks/grid/sol'])
    expect(bad[0].querySelector('.why')?.textContent).toContain('the venue rejected the order')
  })

  it('says what a task of it is started with, a tab away', async () => {
    open('/processes/allocator?tab=params', 'allocator')
    await settle()
    const decl = procs.find(p => p.name === 'allocator')!.declaration
    expect(text('dt')).toEqual(decl.params.map(p => p.name))
    expect(target.querySelectorAll('a.row').length).toBe(0)
  })

  it('keeps the rest of its declaration under About: what it requires, who requires it, how it restarts', async () => {
    open('/processes/allocator?tab=about', 'allocator')
    await settle()
    expect(text('dt').filter(t => t === 'requires').length).toBe(4)
    const hrefs = [...target.querySelectorAll('dd a')].map(a => a.getAttribute('href'))
    for (const p of ['depth-listener', 'orders', 'venue-status', 'account', 'grid', 'market-maker', 'twap']) expect(hrefs).toContain(`/processes/${p}`)
    expect(Object.keys(facts())).toEqual(expect.arrayContaining(['restarts', 'class', 'required by']))
    expect([...target.querySelectorAll('.foot a')].map(a => a.getAttribute('href'))).toEqual(['/processes?tab=requirements&graph=types'])
  })

  it('says so for a process this manager does not have, with the way back', async () => {
    open('/processes/nope', 'nope')
    await settle()
    expect(all()).toContain('nope')
    expect(all()).toContain('No such process')
    expect([...target.querySelectorAll('a')].map(a => a.getAttribute('href'))).toEqual(['/processes'])
    expect(target.querySelector('[role="tab"]')).toBeNull()
  })
})

describe('the Requirements tab', () => {
  it('draws the live tasks a requirement links, each a link to its task, with nothing but its mark and name', async () => {
    open('/processes?tab=requirements')
    await settle()
    const nodes = [...target.querySelectorAll('.node')].map(n => n.getAttribute('data-node'))
    expect(nodes).toContain('allocator/btc')
    expect(nodes).not.toContain('spread-watch/sim_c:perp:BTC')
    const node = target.querySelector('.node[data-node="allocator/btc"]')!
    expect(node.getAttribute('href')).toBe('/tasks/allocator/btc')
    // The mark says its state to a screen reader; the name is all that is written.
    expect(node.textContent?.replace(/\s+/g, '')).toBe('runningallocator/btc')
  })

  it('keeps what is on its own behind one row under the graph', async () => {
    open('/processes?tab=requirements')
    await settle()
    const more = target.querySelector<HTMLButtonElement>('button.row.more')!
    expect(more.textContent?.trim()).toBe('1 on its own')
    expect(more.getAttribute('aria-expanded')).toBe('false')
    expect(target.querySelectorAll('a.row').length).toBe(0)
    more.click()
    await settle()
    expect(get(page).url.searchParams.get('alone')).toBe('1')
    expect([...target.querySelectorAll('a.row')].map(a => a.getAttribute('href'))).toEqual(['/tasks/spread-watch/sim_c%3Aperp%3ABTC'])
  })

  it('shows the processes instead, each a link to its page', async () => {
    open('/processes?tab=requirements&graph=types&alone=1')
    await settle()
    expect([...target.querySelectorAll('.node')].map(n => n.getAttribute('data-node')).sort()).toEqual(procs.map(p => p.name).filter(n => n !== 'spread-watch').sort())
    expect(target.querySelector('.node[data-node="market-maker"]')?.getAttribute('href')).toBe('/processes/market-maker')
    expect([...target.querySelectorAll('a.row')].map(a => a.getAttribute('href'))).toEqual(['/processes/spread-watch'])
  })

  it('switches between tasks and processes in the address, so the view can be shared', async () => {
    open('/processes?tab=requirements')
    await settle()
    ;[...target.querySelectorAll<HTMLButtonElement>('button')].find(b => b.textContent?.trim() === 'Processes' && !b.matches('[role="tab"]'))!.click()
    await settle()
    expect(get(page).url.searchParams.get('graph')).toBe('types')
    expect(target.querySelector('.node[data-node="grid"]')).not.toBeNull()
  })

  it('says why there is no graph: nothing running, or nothing that requires anything', async () => {
    setTasks([])
    open('/processes?tab=requirements')
    await settle()
    expect(all()).toContain('No task is running')
    setTasks(fixtureTasks.filter(t => t.process === 'spread-watch'))
    await settle()
    expect(all()).toContain('No task requires another')
    expect(target.querySelectorAll('.node').length).toBe(0)
    expect(target.querySelector('button.row.more')?.textContent?.trim()).toBe('1 on its own')
  })
})
