// @vitest-environment jsdom
// The frame around every page: where its two lists are, what is behind "⋯", and how it says that the engine is
// simulated or gone.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Shell from './Shell.svelte'
import { simChecks } from '$lib/sim'
import type { ChecksData } from '$lib/sim'
import { feedStatus, health, lastRefresh, loaded, setStacks, setTasks, stacks, stacksLoaded } from '$lib/stores'
import { mount, settle } from '$lib/testing'
import type { Health, StackState, Task } from '$lib/types'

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

const failed = { process: 'dca', id: 'eth', key: 'dca/eth', status: 'error', params: {}, attempt: 1, start: 1, stop_reason: 'error', error: 'boom', traceback: null, started_at: null, stopped_at: '2026-12-21T17:20:29Z' } as unknown as Task
const detached = {
  spec: { name: 'eth-watchers', tasks: [], kind: null, params: null, owner: null, labels: {}, description: null },
  status: 'detached', reason: 'spread-watch/eth stopped by cli', drift: [], live: [], updated_at: '2026-12-21T17:20:30Z', applied_at: null, applied_by: null,
} as StackState

let target: HTMLElement
let unmount: () => void = () => {}
let refreshed = 0

async function open(path = '/') {
  page.set({ url: new URL(path, 'http://engine'), params: {} })
  const m = mount(Shell, { refresh: async () => { refreshed++ } })
  target = m.target
  unmount = () => m.component.$destroy()
  await settle()
}

const nav = () => [...target.querySelectorAll<HTMLAnchorElement>('header nav a')]
const tags = () => [...target.querySelectorAll('.tag')].map(t => t.textContent?.trim())
async function menu() {
  target.querySelector<HTMLButtonElement>('header button[aria-haspopup="menu"]')!.click()
  await settle()
  return [...document.querySelectorAll<HTMLElement>('[role^="menuitem"]')]
}

beforeEach(() => {
  refreshed = 0
  health.set({ status: 'ok' } as Health)
  feedStatus.set('connected')
  loaded.set(true)
})

afterEach(() => {
  unmount()
  unmount = () => {}
  target?.remove()
  document.querySelectorAll('[role="menu"]').forEach(m => m.remove())
  setTasks([], [])
  stacks.set([])
  stacksLoaded.set(false)
  health.set({ status: 'unknown' })
  feedStatus.set('connecting')
  loaded.set(false)
})

describe('the shell', () => {
  it('has the two lists in its bar, the front page being the tasks', async () => {
    await open('/')
    expect(nav().map(a => [a.textContent?.trim(), a.getAttribute('href'), a.getAttribute('aria-current')])).toEqual([['Tasks', '/tasks', 'page'], ['Stacks', '/stacks', null]])
    expect(target.querySelector('.brand')?.getAttribute('href')).toBe('/')
    expect(tags()).toEqual([])
    unmount()
    target.remove()
    await open('/stacks/btc-quote')
    expect(nav().map(a => a.getAttribute('aria-current'))).toEqual([null, 'page'])
  })

  it('marks the other list when it holds something broken, and not the one that is open', async () => {
    setTasks([], [failed])
    setStacks([detached])
    await open('/stacks')
    expect(nav().map(a => a.querySelector('.pip')?.getAttribute('aria-label') ?? null)).toEqual(['something failed', null])
    unmount()
    target.remove()
    await open('/tasks')
    expect(nav().map(a => a.querySelector('.pip') !== null)).toEqual([false, true])
  })

  it('keeps the other pages, the colour mode and a refresh behind "⋯"', async () => {
    await open('/metrics')
    const items = await menu()
    expect(items.map(i => [i.textContent?.trim(), i.getAttribute('href')])).toEqual([
      ['Processes', '/processes'], ['Metrics', '/metrics'], ['Activity', '/activity'], ['Theme: dark', null], ['Refresh now', null],
    ])
    expect(items[1].getAttribute('aria-checked')).toBe('true')
    // Dark until another is picked: light, then the system's, then dark again.
    expect(document.documentElement.dataset.mode).toBe('dark')
    items[3].click()
    expect(document.documentElement.dataset.mode).toBe('light')
    expect((await menu())[3].textContent?.trim()).toBe('Theme: light')
    ;(await menu())[3].click()
    expect((await menu())[3].textContent?.trim()).toBe('Theme: system')
    ;(await menu())[3].click()
    expect(document.documentElement.dataset.mode).toBe('dark')
    expect((await menu())[3].textContent?.trim()).toBe('Theme: dark')
  })

  it('says that the engine is simulated, and offers the simulator\'s page then', async () => {
    health.set({ status: 'ok', sim: true } as Health)
    await open('/')
    expect(tags()).toEqual(['Sim'])
    expect((await menu()).map(i => i.textContent?.trim())).toContain('Simulator')
    // The tag leads to the simulator's page, and carries the dot of the nav while one of its checks fails.
    const sim = target.querySelector<HTMLAnchorElement>('a.sim')!
    expect(sim.getAttribute('href')).toBe('/sim')
    expect(sim.querySelector('.pip')).toBeNull()
    simChecks.set({ since: 0, config: {}, checks: [{ status: 'fail' }, { status: 'ok' }] } as unknown as ChecksData)
    await settle()
    expect(sim.querySelector('.pip')?.getAttribute('aria-label')).toBe('1 failing check')
    simChecks.set(null)
  })

  it('says what an engine that answers with errors said, instead of that it does not answer', async () => {
    loaded.set(false)
    health.set({ status: 'offline', fault: '500: boom' })
    await open('/')
    expect(target.querySelector('main [role=alert]')?.textContent?.replace(/\s+/g, ' ')).toContain('The engine answers with an error 500: boom')
    expect(target.querySelector<HTMLButtonElement>('button.tag')?.title).toContain('answers with an error (500: boom)')
    health.set({ status: 'offline' })
    await settle()
    expect(target.querySelector('main [role=alert]')?.textContent).toContain('The engine does not answer')
  })

  it('says on every page that the engine stopped answering, greys what it last knew, and tries again when asked', async () => {
    lastRefresh.set('17:20:04')
    health.set({ status: 'offline' } as Health)
    await open('/stacks')
    expect(tags()).toEqual(['Offline'])
    expect(target.querySelector('.shell')?.classList.contains('offline')).toBe(true)
    const tag = target.querySelector<HTMLButtonElement>('button.tag')!
    expect(tag.title).toContain('has not answered since 17:20:04')
    tag.click()
    await settle()
    expect(refreshed).toBe(1)
    health.set({ status: 'ok' } as Health)
    await settle()
    expect(tags()).toEqual([])
    expect(target.querySelector('.shell')?.classList.contains('offline')).toBe(false)
  })

  it('says that it is reconnecting while the feed is down and the engine still answers', async () => {
    feedStatus.set('reconnecting')
    await open('/')
    expect(tags()).toEqual(['Reconnecting'])
    expect(target.querySelector('.shell')?.classList.contains('offline')).toBe(false)
  })

  it('swallows a second press on a button whose action is running', async () => {
    await open('/')
    const main = target.querySelector('main')!
    const button = document.createElement('button')
    let presses = 0
    button.addEventListener('click', () => { presses++ })
    main.appendChild(button)
    button.click()
    button.setAttribute('aria-busy', 'true')
    button.click()
    expect(presses).toBe(1)
  })
})
