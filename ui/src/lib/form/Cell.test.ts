// @vitest-environment jsdom
// A value's cell inside the task form: what arriving on it selects, what typing replaces, and the hint for a market
// the engine's list does not have.
import { afterEach, describe, expect, it } from 'vitest'
import TaskForm from './TaskForm.svelte'
import { MARKET_ID_FORMAT } from '$lib/markets'
import { loaded, processes, setTasks } from '$lib/stores'
import { fakeEngine, settle } from '$lib/testing'
import type { Call } from '$lib/testing'
import type { Process, ProcessSchema } from '$lib/types'
import { pathKey } from './model'

const realFetch = globalThis.fetch
const MARKETS = {
  exchanges: [{ id: 'perp', kind: 'perp', markets: [{ id: 'AVAX', base: 'avalanche', quote: 'usd-coin', multiplier: '1' }, { id: 'BTC', base: 'bitcoin', quote: 'usd-coin', multiplier: '1' }] }],
  assets: { avalanche: { symbol: 'AVAX', name: 'Avalanche' }, bitcoin: { symbol: 'BTC', name: 'Bitcoin' }, 'usd-coin': { symbol: 'USDC', name: 'USD Coin' } },
}
const watcher = {
  name: 'watcher', description: null, requirements: [],
  schema: {
    type: 'object', required: ['market'],
    properties: { market: { type: 'string', format: MARKET_ID_FORMAT, title: 'Market' }, depth: { type: 'integer', default: 10, title: 'Depth' } },
  } as unknown as ProcessSchema,
} as unknown as Process

let target: HTMLElement
let calls: Call[]

function open() {
  calls = fakeEngine(c => c.path === '/markets' ? { json: [{ id: 'hl', venue: 'hyperliquid', platform: 'hyperliquid', name: 'Hyperliquid', testnet: false }] }
    : c.path === '/markets/hl' ? { json: MARKETS } : { json: {} })
  processes.set([watcher])
  setTasks([], [])
  loaded.set(true)
  target = document.createElement('div')
  document.body.appendChild(target)
  new TaskForm({ target, props: { process: 'watcher' }, context: new Map([['refresh', async () => {}]]) })
}

afterEach(() => {
  target?.remove()
  globalThis.fetch = realFetch
  processes.set([])
  loaded.set(false)
})

const cell = (...path: (string | number)[]) => target.querySelector<HTMLTextAreaElement>(`[data-k="${pathKey(path)}"] textarea`)!

describe('a cell', () => {
  it('selects the whole value of a cell arrived at, so typing replaces it; an untouched default is replaced wherever the caret is', async () => {
    open()
    await settle()
    const depth = cell('depth')
    depth.focus()
    await settle()
    expect([depth.selectionStart, depth.selectionEnd]).toEqual([0, 2])
    // The first press on a cell just arrived at keeps the selection: "10" does not become "1020".
    depth.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect([depth.selectionStart, depth.selectionEnd]).toEqual([0, 2])
    // A second press puts the caret. The default is still nobody's: the next key replaces all of it.
    depth.setSelectionRange(2, 2)
    depth.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    expect([depth.selectionStart, depth.selectionEnd]).toEqual([2, 2])
    depth.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, cancelable: true, data: '2' }))
    expect([depth.selectionStart, depth.selectionEnd]).toEqual([0, 2])
    // What was typed is the reader's: the caret stays where it was put.
    depth.value = '25'
    depth.dispatchEvent(new Event('input', { bubbles: true }))
    await settle()
    depth.setSelectionRange(2, 2)
    depth.dispatchEvent(new InputEvent('beforeinput', { bubbles: true, cancelable: true, data: '0' }))
    expect([depth.selectionStart, depth.selectionEnd]).toEqual([2, 2])
  })


  it('keeps the value of a cell that Enter is pressed on with its list open, and marks it in the list', async () => {
    open()
    await settle()
    const market = cell('market')
    const key = (k: string, o: KeyboardEventInit = {}) => market.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true, ...o }))
    market.focus()
    market.value = 'hl:perp:BTC'
    market.dispatchEvent(new Event('input', { bubbles: true }))
    await new Promise(r => setTimeout(r, 200))
    await settle()
    key('Enter')
    await settle()
    expect(market.value).toBe('hl:perp:BTC')
    // Opened again on a filled cell, the list is all of them with the one held marked: Enter takes that one, not the first.
    market.focus()
    if (!document.querySelector('[role="option"]')) key('ArrowDown', { altKey: true })
    await new Promise(r => setTimeout(r, 200))
    await settle()
    const options = [...document.querySelectorAll('[role="option"]')]
    expect(options.length).toBeGreaterThan(1)
    expect(options.filter(o => o.getAttribute('aria-selected') === 'true').map(o => o.querySelector('.ov')!.textContent)).toEqual(['hl:perp:BTC'])
    key('Enter')
    await settle()
    expect(market.value).toBe('hl:perp:BTC')
  })

  it('puts back what a cell had on Escape, selected: the next key replaces it', async () => {
    open()
    await settle()
    const depth = cell('depth')
    depth.focus()
    await settle()
    depth.value = '250'
    depth.dispatchEvent(new Event('input', { bubbles: true }))
    await settle()
    depth.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }))
    await settle()
    expect(depth.value).toBe('10')
    expect([depth.selectionStart, depth.selectionEnd]).toEqual([0, 2])
    // Shift+Enter is Enter the other way, never a line break in a one-line value.
    depth.value = '25'
    depth.dispatchEvent(new Event('input', { bubbles: true }))
    await settle()
    const e = new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true })
    depth.dispatchEvent(e)
    await settle()
    expect(e.defaultPrevented).toBe(true)
    expect(depth.value).toBe('25')
    expect(document.activeElement).toBe(cell('market'))
  })

  it('says once, quietly, that a market is not in the engine\'s list, and takes it all the same', async () => {
    open()
    await settle()
    const market = cell('market')
    const typeIn = async (value: string) => {
      market.focus()
      market.value = value
      market.dispatchEvent(new Event('input', { bubbles: true }))
      await new Promise(r => setTimeout(r, 200))
      await settle()
    }
    const hint = () => target.querySelector('.pop.none')
    await typeIn('hl:perp:B')
    expect([...document.querySelectorAll('[role="option"]')].map(o => o.getAttribute('data-value') ?? o.textContent?.trim()).join(' ')).toContain('hl:perp:BTC')
    expect(hint()).toBeNull()
    await typeIn('hl:perp:NOPE')
    expect(document.querySelector('[role="option"]')).toBeNull()
    expect(hint()!.textContent).toBe('not in the engine\'s list')
    expect(hint()!.getAttribute('role')).toBe('status')
    // No error, and it is sent as typed.
    market.blur()
    await settle()
    expect(hint()).toBeNull()
    expect(target.querySelector('[aria-invalid="true"]')).toBeNull()
    const id = target.querySelector<HTMLInputElement>('input[aria-label="Task id"]')!
    id.focus()
    id.value = 'nope'
    id.dispatchEvent(new Event('input', { bubbles: true }))
    await settle()
    target.querySelector<HTMLButtonElement>('[data-form-bar] .btn.primary')!.click()
    await settle()
    expect(calls.find(c => c.method === 'POST')).toMatchObject({ path: '/task/watcher/nope', body: { params: { market: 'hl:perp:NOPE' } } })
  })
})
