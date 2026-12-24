import { beforeEach, describe, expect, it, vi } from 'vitest'
import { get, writable } from 'svelte/store'
import { goto } from '$app/navigation'
import { bindParam, queryParam } from './url'

// The open page, as the router would hold it; `goto` (a spy, see test-setup.ts) moves it as the router would.
const page = vi.hoisted(() => {
  type Page = { url: URL }
  let value: Page = { url: new URL('http://engine/tasks') }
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

const open = (path: string) => page.set({ url: new URL(path, 'http://engine') })
const tick = () => new Promise<void>(r => queueMicrotask(r))

beforeEach(() => {
  vi.mocked(goto).mockReset().mockImplementation(async url => open(String(url)))
  open('/tasks')
})

describe('view state in the URL', () => {
  it('reads a param, and falls back when it is absent or not allowed', () => {
    const status = queryParam('status', 'all', ['all', 'failed', 'stopped'])
    expect(get(status)).toBe('all')
    open('/tasks?status=failed')
    expect(get(status)).toBe('failed')
    open('/tasks?status=bogus')
    expect(get(status)).toBe('all')
  })

  it('writes in place, keeps focus and scroll, and leaves the default out', async () => {
    const status = queryParam('status', 'all')
    status.set('failed')
    await tick()
    expect(String(vi.mocked(goto).mock.calls[0][0])).toBe('http://engine/tasks?status=failed')
    expect(vi.mocked(goto).mock.calls[0][1]).toEqual({ replaceState: true, keepFocus: true, noScroll: true })
    status.set('all')
    await tick()
    expect(String(vi.mocked(goto).mock.calls[1][0])).toBe('http://engine/tasks')
  })

  it('does not navigate for a value the URL already holds', async () => {
    const status = queryParam('status', 'all')
    const q = queryParam('q', '')
    // As a bound control does when it mounts: the default on a bare URL, the URL's own value on a deep link.
    status.set('all')
    q.set('')
    await tick()
    open('/tasks?status=failed')
    status.set('failed')
    await tick()
    expect(goto).not.toHaveBeenCalled()
    // A pending write counts as what the URL holds, so going back to the old value before it lands still writes.
    status.set('all')
    status.set('failed')
    await tick()
    expect(goto).toHaveBeenCalledTimes(1)
    expect(String(vi.mocked(goto).mock.calls[0][0])).toBe('http://engine/tasks?status=failed')
  })

  it('lands two params set together in one navigation', async () => {
    queryParam('status', 'all').set('failed')
    queryParam('q', '').set('doge')
    await tick()
    expect(goto).toHaveBeenCalledTimes(1)
    expect(String(vi.mocked(goto).mock.calls[0][0])).toBe('http://engine/tasks?status=failed&q=doge')
  })

  it('lands two params set a moment apart, while the first navigation is still under way', async () => {
    // As the router does it: the page moves some time after `goto` was called.
    vi.mocked(goto).mockImplementation(url => new Promise(done => setTimeout(() => { open(String(url)); done() }, 5)))
    queryParam('status', 'all').set('failed')
    await tick()
    queryParam('group', 'stack').set('none')
    await new Promise(r => setTimeout(r, 30))
    expect(get(page).url.search).toBe('?status=failed&group=none')
    // Once it has settled, a write starts from the page again.
    open('/tasks?q=doge')
    queryParam('status', 'all').set('stopped')
    await new Promise(r => setTimeout(r, 30))
    expect(get(page).url.search).toBe('?q=doge&status=stopped')
  })

  it('does not carry a pending write over to another page', async () => {
    vi.mocked(goto).mockImplementation(() => new Promise(() => {}))
    queryParam('status', 'all').set('failed')
    await tick()
    open('/stacks')
    queryParam('q', '').set('doge')
    await tick()
    expect(String(vi.mocked(goto).mock.calls[1][0])).toBe('http://engine/stacks?q=doge')
  })

  it('binds a store both ways: the URL wins on load and on Back, the store writes the URL', async () => {
    open('/sim?tab=faults')
    const tab = writable('markets')
    const stop = bindParam(tab, 'tab', 'markets', ['markets', 'faults', 'truth'])
    expect(get(tab)).toBe('faults')
    tab.set('truth')
    await tick()
    expect(String(vi.mocked(goto).mock.calls[0][0])).toBe('http://engine/sim?tab=truth')
    open('/sim')
    expect(get(tab)).toBe('markets')
    stop()
    tab.set('faults')
    await tick()
    expect(goto).toHaveBeenCalledTimes(1)
  })
})
