// @vitest-environment jsdom
// The Stacks list and a stack's page as the reader gets them: what needs a look first with its reason, every state
// of the list, and what a stack's page says and offers.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import List from '../../../routes/stacks/+page.svelte'
import Stack from '../../../routes/stacks/[name]/+page.svelte'
import { lastWrite } from './result'
import { selectedStack, setStacks, stacks, stacksLoaded, stackWrite } from '$lib/stores'
import { fakeEngine, mount, settle } from '$lib/testing'
import type { StackState } from '$lib/types'
import fixture from '$lib/fixtures/stacks.json'

// The open page, as the router would hold it.
const page = vi.hoisted(() => {
  type Page = { url: URL, params: Record<string, string> }
  let value: Page = { url: new URL('http://engine/stacks'), params: {} }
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

const all = fixture.stacks as unknown as StackState[]
const realFetch = globalThis.fetch
let target: HTMLElement
let unmount: () => void = () => {}

function open(path: string, name?: string) {
  page.set({ url: new URL(path, 'http://engine'), params: name ? { name } : {} })
  const m = mount(name ? Stack : List, {})
  target = m.target
  unmount = () => m.component.$destroy()
}

const text = (sel: string) => [...target.querySelectorAll(sel)].map(e => e.textContent?.trim().replace(/\s+/g, ' '))
const button = (label: string) => [...target.querySelectorAll('button')].find(b => b.textContent?.trim() === label)

beforeEach(() => {
  // jsdom lays nothing out, so it has no ResizeObserver; the tabs only use it to place their indicator.
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.mocked(goto).mockReset().mockImplementation(async url => page.set({ url: new URL(String(url), 'http://engine'), params: get(page).params }))
  fakeEngine(c => c.path.endsWith('/audit') ? { json: { entries: fixture.audit } } : { json: [] })
})

afterEach(() => {
  unmount()
  unmount = () => {}
  target?.remove()
  vi.unstubAllGlobals()
  globalThis.fetch = realFetch
  stacks.set([])
  stacksLoaded.set(false)
  stackWrite.set(null)
  selectedStack.set(null)
  lastWrite.set(null)
})

describe('the Stacks list', () => {
  const rows = () => [...target.querySelectorAll<HTMLAnchorElement>('a.row')]

  it('puts what needs a look first, each with why in one line, and what is paused on purpose last', async () => {
    setStacks(all)
    open('/stacks')
    await settle()
    expect(rows().map(r => r.querySelector('.name')?.textContent).slice(0, 4)).toEqual(['demo-beta', 'demo-epsilon', 'demo-sigma', 'funding-alerts'])
    expect(rows()[0].querySelector('.why.bad')?.textContent).toContain('orders/beta')
    expect(rows()[1].querySelector('.why.warn')?.textContent).toBe('hedger/epsilon restarted with other params by ops')
    expect(rows()[3].querySelector('.why')?.textContent).toBe('funding-watch/all-venues failed')
    expect(rows()[0].querySelector('svg')?.getAttribute('aria-label')).toBe('failed')
    expect(rows()[0].getAttribute('href')).toBe('/stacks/demo-beta')
    // A stack that is as declared is a mark and a name.
    const quiet = rows().find(r => r.textContent?.includes('demo-chi'))!
    expect(quiet.querySelector('svg')?.getAttribute('aria-label')).toBe('as declared')
    expect(quiet.querySelectorAll('span').length).toBe(1)
    expect(rows().at(-1)?.querySelector('.name')?.textContent).toBe('demo-delta')
    expect(rows().at(-1)?.querySelector('.when')?.textContent).toBe('paused by ops')
  })

  it('links to the form that declares a new one', async () => {
    setStacks(all)
    open('/stacks')
    await settle()
    expect([...target.querySelectorAll('a.btn')].map(a => [a.textContent, a.getAttribute('href')])).toEqual([['New stack', '/stacks/new']])
  })

  it('says why it is empty: loading, no stack yet, or a search that matches none', async () => {
    open('/stacks')
    await settle()
    expect(target.querySelector('[aria-busy="true"]')).not.toBeNull()
    expect(rows()).toEqual([])
    unmount()
    target.remove()

    setStacks([])
    open('/stacks')
    await settle()
    expect(target.textContent).toContain('No stacks yet')
    unmount()
    target.remove()

    setStacks(all)
    open('/stacks?q=nothing-like-it')
    await settle()
    expect(target.textContent).toContain('No stack matches “nothing-like-it”')
    expect(rows()).toEqual([])
    button('Clear')!.click()
    await settle()
    expect(rows().length).toBe(all.length)
  })

  it('searches names and the tasks a stack declares', async () => {
    setStacks(all)
    open('/stacks?q=hedger/epsilon')
    await settle()
    expect(rows().map(r => r.querySelector('.name')?.textContent)).toEqual(['demo-epsilon'])
  })
})

describe('a stack\'s page', () => {
  const meta = () => target.querySelector('.meta')?.textContent?.replace(/\s+/g, ' ').trim()
  const tabs = () => [...target.querySelectorAll('[role="tab"]')].map(t => t.textContent?.trim())

  it('says what it is and offers the write that puts it right', async () => {
    setStacks(all)
    open('/stacks/funding-alerts', 'funding-alerts')
    await settle()
    expect(get(selectedStack)).toBe('funding-alerts')
    expect(target.querySelector('h1')?.textContent?.trim()).toBe('funding-alerts')
    expect(target.querySelector('header svg')?.getAttribute('aria-label')).toBe('drifted')
    expect(meta()).toBe('drifted · ops')
    expect(tabs()).toEqual(['Tasks', 'Declaration', 'History'])
    // The task that is off, with its error in one line.
    expect(target.querySelector('a.row .why.bad')?.textContent).toContain('RuntimeError')
    button('Apply again')!.click()
    expect(get(stackWrite)).toEqual({ mode: 'resume', name: 'funding-alerts' })
  })

  it('keeps a stack that is as declared quiet, offers its pause, and shows only a write that did not go through', async () => {
    setStacks(all)
    open('/stacks/demo-chi', 'demo-chi')
    await settle()
    expect(meta()).toBe('CHI: a maker and its hedger · desk')
    expect(button('Apply again')).toBeUndefined()
    expect(target.querySelectorAll('a.row').length).toBe(3)
    button('Pause')!.click()
    expect(get(stackWrite)).toEqual({ mode: 'pause', name: 'demo-chi' })

    // One button whatever it does: the focus a dialog gives back stays on it when Pause becomes Resume.
    const pause = button('Pause')!
    setStacks(all.map(s => s.spec.name === 'demo-chi' ? { ...s, status: 'paused' as const } : s))
    await settle()
    expect(button('Resume')).toBe(pause)
    setStacks(all)
    await settle()

    // A write that went through is a toast's to say: nothing stays on the page.
    lastWrite.set({ name: 'demo-chi', title: 'Your changes are applied', detail: 'Restarted maker/chi, left 2 as they were.', at: new Date().toISOString() })
    await settle()
    expect(target.querySelector('.result')).toBeNull()
    lastWrite.set({ name: 'demo-chi', title: 'It stopped part way', detail: 'maker/chi did not start.', at: new Date().toISOString(), bad: true })
    await settle()
    expect(target.querySelector('[role="alert"]')?.textContent).toBe('It stopped part way. maker/chi did not start.')
    // A result is about this visit: it does not follow the reader to another stack.
    unmount()
    expect(get(lastWrite)).toBeNull()
    unmount = () => {}
  })

  it('keeps every other write one click away, with the form as a link', async () => {
    setStacks(all)
    open('/stacks/demo-sigma', 'demo-sigma')
    await settle()
    target.querySelector<HTMLButtonElement>('button[aria-haspopup="menu"]')!.click()
    await settle()
    const items = [...document.querySelectorAll('[role="menuitem"]')]
    expect(items.map(i => i.textContent?.trim())).toEqual(['Pause', 'Edit', 'Release, its tasks keep running', 'Remove and stop its tasks'])
    expect(items[1].getAttribute('href')).toBe('/stacks/demo-sigma/edit')
    ;(items[3] as HTMLElement).click()
    expect(get(stackWrite)).toEqual({ mode: 'remove', name: 'demo-sigma' })
  })

  it('says who paused it and offers to resume', async () => {
    setStacks(all)
    open('/stacks/demo-delta', 'demo-delta')
    await settle()
    expect(meta()).toBe('paused by ops · DELTA: a maker and its hedger · desk')
    button('Resume')!.click()
    expect(get(stackWrite)).toEqual({ mode: 'resume', name: 'demo-delta' })
    expect(button('Pause')).toBeUndefined()
  })

  it('lists the tasks that are off first', async () => {
    setStacks(all)
    open('/stacks/demo-sigma', 'demo-sigma')
    await settle()
    expect(target.querySelector('a.row .name')?.textContent).toBe('maker/sigma')
    expect(target.querySelector('a.row')?.getAttribute('href')).toBe('/tasks/maker/sigma')
  })

  it('shows its declaration as stored, with the way to its form', async () => {
    setStacks(all)
    open('/stacks/demo-chi?tab=declaration', 'demo-chi')
    await settle()
    expect(JSON.parse(target.querySelector('pre')!.textContent!).name).toBe('demo-chi')
    expect(target.querySelector('[role="tabpanel"] a.btn')?.getAttribute('href')).toBe('/stacks/demo-chi/edit')
  })

  it('says so when no stack has the name, with the way back', async () => {
    setStacks(all)
    open('/stacks/nope', 'nope')
    await settle()
    expect(meta()).toBe('No such stack. It may have been removed.')
    expect(target.querySelector('a.btn')?.getAttribute('href')).toBe('/stacks')
    expect(target.querySelector('[role="tablist"]')).toBeNull()
  })
})
