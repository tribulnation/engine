// @vitest-environment jsdom
// The Activity page as the reader gets it: the search comes from the URL and goes back into it, a row that arrives
// while the reader is down the list waits behind "n new" and comes in when asked, and a failed load says so.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import Activity from '../../../routes/activity/+page.svelte'
import { controlFeed, stacks } from '$lib/stores'
import { fakeEngine, mount, settle } from '$lib/testing'
import type { Call, Reply } from '$lib/testing'
import type { AuditEntry, ControlAction, TaskAuditEntry } from '$lib/types'

// The open page, as the router would hold it.
const page = vi.hoisted(() => {
  type Page = { url: URL, params: Record<string, string> }
  let value: Page = { url: new URL('http://engine/activity'), params: {} }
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

const taskEntry = (over: Partial<TaskAuditEntry>): TaskAuditEntry => ({
  ts: '2030-01-01T17:20:12Z', process: 'spread-watch', id: 'eth-kraken', action: 'stop', actor: 'cli', door: null,
  params: null, outcome: 'done', error: null, ...over,
})
const stackEntry = (over: Partial<AuditEntry>): AuditEntry => ({
  stack: 'btc-quote', ts: '2030-01-01T17:20:02Z', actor: 'ana', action: 'apply', plan: null, result: null, note: null, ...over,
})
const STORED = [
  taskEntry({}),
  stackEntry({}),
  stackEntry({ ts: '2030-01-01T17:20:05Z', stack: 'btc-recorders', action: 'pause' }),
]
const auto = (key: string, ts: string): ControlAction => ({ action: 'auto-start', key, actor: 'quote/btc', cause: null, ts })

const realFetch = globalThis.fetch
let target: HTMLElement
let unmount: () => void = () => {}

async function open(path: string, answer: (c: Call) => Reply = () => ({ json: STORED })) {
  fakeEngine(answer)
  page.set({ url: new URL(path, 'http://engine'), params: {} })
  const m = mount(Activity, {})
  target = m.target
  unmount = () => m.component.$destroy()
  await settle()
}

const lines = () => [...target.querySelectorAll('.act')].map(e => e.textContent?.trim().replace(/\s+/g, ' '))
const button = (label: string) => [...target.querySelectorAll('button')].find(b => b.textContent?.trim().replace(/\s+/g, ' ') === label)

/** Scroll the page, as far as the page can tell. */
function scrollTo(y: number) {
  Object.defineProperty(window, 'pageYOffset', { value: y, configurable: true })
  window.dispatchEvent(new Event('scroll'))
}

beforeEach(() => {
  vi.mocked(goto).mockReset().mockImplementation(async url => page.set({ url: new URL(String(url), 'http://engine'), params: get(page).params }))
  vi.stubGlobal('scrollTo', (o: { top: number }) => scrollTo(o.top))
})

afterEach(() => {
  unmount()
  unmount = () => {}
  target?.remove()
  vi.unstubAllGlobals()
  globalThis.fetch = realFetch
  scrollTo(0)
  controlFeed.set([])
  stacks.set([])
})

describe('the Activity page', () => {
  it('lists what was done newest first, one line each under its day', async () => {
    await open('/activity')
    expect(lines().map(l => l?.split(' ').slice(1, 4).join(' '))).toEqual(['cli stopped spread-watch/eth-kraken', 'ana paused btc-recorders', 'ana applied btc-quote'])
    expect(target.querySelectorAll('.day')).toHaveLength(1)
    expect([...target.querySelectorAll('.act a')].map(a => a.getAttribute('href'))).toEqual(['/tasks/spread-watch/eth-kraken', '/stacks/btc-recorders', '/stacks/btc-quote'])
  })

  it('takes the search from the URL, over who, what and the name', async () => {
    await open('/activity?q=ana+paused')
    expect(lines()).toHaveLength(1)
    expect(lines()[0]).toContain('ana paused btc-recorders')
  })

  it('says when nothing matches the search, and one press clears it', async () => {
    await open('/activity?q=nobody')
    expect(lines()).toEqual([])
    expect(target.textContent).toContain('No action matches “nobody”')
    button('Clear')?.click()
    await settle()
    expect(get(page).url.search).toBe('')
    expect(lines()).toHaveLength(3)
  })

  it('holds a row that arrives while the reader is down the list, and brings it in when asked', async () => {
    await open('/activity')
    scrollTo(300)
    await settle()
    controlFeed.set([auto('mid/btc', '2030-01-01T17:21:00Z')])
    await settle()
    expect(lines()).toHaveLength(3)
    expect(button('1 new action')).toBeTruthy()
    button('1 new action')?.click()
    await settle()
    expect(lines()[0]).toContain('engine started mid/btc')
    expect(lines()).toHaveLength(4)
    expect(target.querySelectorAll('.value-changed')).toHaveLength(1)
  })

  it('lets a row in at once while the reader is at the top, marked as new', async () => {
    await open('/activity')
    controlFeed.set([auto('mid/btc', '2030-01-01T17:21:00Z')])
    await settle()
    expect(lines()).toHaveLength(4)
    expect(target.querySelector('.value-changed')?.textContent).toContain('mid/btc')
    expect(target.querySelector('.news')).toBeNull()
  })

  it('says why the history could not be loaded and tries again on request', async () => {
    let fail = true
    await open('/activity', () => fail ? { status: 500, json: { detail: 'audit log is locked' } } : { json: STORED })
    expect(target.textContent).toContain('Could not load the activity')
    expect(target.textContent).toContain('audit log is locked')
    fail = false
    ;[...target.querySelectorAll('button')].find(b => b.textContent?.includes('Try again'))?.click()
    await settle()
    expect(lines()).toHaveLength(3)
    expect(target.textContent).not.toContain('Could not load the activity')
  })
})
