import { afterEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { createFeed, handleEvent, pollOnce } from './ws'
import { loaded, stacks, stacksLoaded } from './stores'
import { fakeEngine } from './testing'
import type { StackState } from './types'
import fixture from './fixtures/stacks.json'

const all = fixture.stacks as unknown as StackState[]
const realFetch = globalThis.fetch

afterEach(() => {
  globalThis.fetch = realFetch
  stacks.set([])
  stacksLoaded.set(false)
  loaded.set(false)
  vi.unstubAllGlobals()
})

describe('stack feed events', () => {
  it('replaces, updates and removes stacks', () => {
    handleEvent({ t: 'stacks', data: all })
    expect(get(stacksLoaded)).toBe(true)
    expect(get(stacks).map(s => s.spec.name)).toEqual(all.map(s => s.spec.name).sort())
    const epsilon = all.find(s => s.spec.name === 'demo-epsilon')!
    handleEvent({ t: 'stack', data: { ...epsilon, status: 'applied', drift: [] } })
    expect(get(stacks).find(s => s.spec.name === 'demo-epsilon')?.status).toBe('applied')
    expect(get(stacks)).toHaveLength(all.length)
    handleEvent({ t: 'stack_removed', name: 'demo-epsilon' })
    expect(get(stacks).some(s => s.spec.name === 'demo-epsilon')).toBe(false)
  })
})

describe('polling', () => {
  it('reads stacks with the rest', async () => {
    fakeEngine(c => ({ json: c.path === '/stacks' ? all : c.path === '/health' ? { status: 'ok' } : [] }))
    await pollOnce()
    expect(get(stacks)).toHaveLength(all.length)
  })

  it('keeps going on an engine without stacks (404)', async () => {
    fakeEngine(c => c.path === '/stacks' ? { status: 404, json: { detail: 'Not Found' } } : { json: c.path === '/health' ? { status: 'ok' } : [] })
    await pollOnce()
    expect(get(stacksLoaded)).toBe(false)
    expect(get(stacks)).toEqual([])
  })
})

describe('the feed', () => {
  it('reads once over HTTP as soon as the websocket fails to connect', async () => {
    fakeEngine(c => ({ json: c.path === '/stacks' ? all : c.path === '/health' ? { status: 'ok' } : [] }))
    /** A websocket that never opens: it closes as soon as it is made. */
    class Dead {
      onclose: (() => void) | null = null
      constructor() { queueMicrotask(() => this.onclose?.()) }
      close() {}
    }
    vi.stubGlobal('WebSocket', Dead)
    const seen: string[] = []
    const feed = createFeed(s => seen.push(s))
    await vi.waitFor(() => expect(get(stacks)).toHaveLength(all.length))
    feed.destroy()
    // The page has its data while the feed is still on its first retry, long before it gives up and polls.
    expect(get(loaded)).toBe(true)
    expect(seen).not.toContain('polling')
  })
})
