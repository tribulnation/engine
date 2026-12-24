// @vitest-environment jsdom
// The Simulator page as the reader gets it: the verdict in the head, the failing check open first with the way to
// Truth and the rest folded, a control whose result shows before the feed's next message, typed input that live
// updates leave alone, and an event log that holds its rows while paused.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import Sim from '../../../routes/sim/+page.svelte'
import { addSimEvents, clearSim, handleSimMessage } from '$lib/sim'
import type { AssetData, EventData, FaultData, MarketData, SimSnapshot } from '$lib/sim'
import { health, loaded } from '$lib/stores'
import { fakeEngine, mount, settle } from '$lib/testing'
import type { Call, Reply } from '$lib/testing'

// The open page, as the router would hold it.
const page = vi.hoisted(() => {
  type Page = { url: URL, params: Record<string, string> }
  let value: Page = { url: new URL('http://engine/sim'), params: {} }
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

const BOOK = { half_spread: '0.0001', level_step: '0.0001', level_qty: '0.5', levels: 20, basis: '0', basis_noise: '0', touch_fill: '0.3' }
const market = (id: string, position: string): MarketData => {
  const [account, , symbol] = id.split(':')
  return {
    id, account, symbol, asset: symbol, tick_size: '0.1', step_size: '0.001', book: BOOK, mid: '60000',
    bids: [{ price: '59994', qty: '0.5' }], asks: [{ price: '60006', qty: '0.5' }], position, entry: '0', orders: [],
  } as MarketData
}
const asset = (id: string, mid: string): AssetData => ({ id, mid, volatility: '0.003', script_left: 0, markets: [`hl:perp:${id}`, `kraken:perp:${id}`] })
const fill = (seq: number): EventData => ({
  type: 'fill', seq, at: seq, ts: '2030-01-01T00:00:00Z', trade_id: `t${seq}`, account: 'hl', market: 'hl:perp:BTC', order_id: `o${seq}`, client_id: null,
  side: 1, qty: '0.1', price: '60000', maker: true, counterparty: null, position: '0.1',
} as EventData)

function snapshot(): SimSnapshot {
  return {
    t: 'sim_snapshot',
    info: { source: 'engine.sim.toml', seed: 5, tick: 0.1, started_at: '2030-01-01T00:00:00Z', fault_kinds: ['reject', 'outage'], methods: ['place_order'] },
    state: {
      at: 200.4, crowd: { paused: false },
      assets: [asset('BTC', '60000')],
      markets: [market('hl:perp:BTC', '9.521'), market('kraken:perp:BTC', '0')],
      accounts: [
        { id: 'hl', venue_id: 'sim', quote: 'USDC', latency: 0, equity: '1000', free: '900', margin: '100', markets: ['hl:perp:BTC'] },
        { id: 'kraken', venue_id: 'sim', quote: 'USDC', latency: 0, equity: '1000', free: '1000', margin: '0', markets: ['kraken:perp:BTC'] },
      ],
      faults: [], beliefs: [],
    },
    checks: {
      since: 0,
      config: { groups: { BTC: { markets: { 'hl:perp:BTC': '1', 'kraken:perp:BTC': '1' }, target: '0', tolerance: '0.001' } }, limits: {}, settle_within: 5, track_within: 3, interval: 1 },
      checks: [
        { name: 'exposure_settles', label: 'Net exposure settles within 5 s', detail: '', status: 'fail', count: 1, first_failed_at: 10, checked_at: 200,
          violations: ['BTC: net 9.521 still off target 0 at the end, since t+4.43s'] },
        { name: 'no_self_trades', label: 'No self-trades', detail: '', status: 'pass', count: 0, first_failed_at: null, checked_at: 200, violations: [] },
      ],
    },
    events: [fill(1), fill(2)],
    last_seq: 2,
  }
}

const realFetch = globalThis.fetch
let target: HTMLElement
let unmount: () => void = () => {}
let calls: Call[]

/** The engine behind the page: `answer` for the page's own calls, empty market listings (no icons) for the rest. */
function open(path: string, answer: (c: Call) => Reply | null = () => null) {
  calls = fakeEngine(c => answer(c) ?? (c.path.startsWith('/markets/') ? { json: { exchanges: [], assets: {} } } : { json: [] }))
  page.set({ url: new URL(path, 'http://engine'), params: {} })
  const m = mount(Sim, {})
  target = m.target
  unmount = () => m.component.$destroy()
}

const text = (sel: string) => [...target.querySelectorAll(sel)].map(e => e.textContent?.trim().replace(/\s+/g, ' '))
const button = (label: string) => [...target.querySelectorAll('button')].find(b => (b.getAttribute('aria-label') ?? b.textContent?.trim()) === label)

beforeEach(() => {
  // jsdom lays nothing out, so it has no ResizeObserver; the tabs only use it to place their indicator.
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.mocked(goto).mockReset().mockImplementation(async url => page.set({ url: new URL(String(url), 'http://engine'), params: get(page).params }))
  health.set({ status: 'ok', processes: [], tasks: 0, sim: true })
  loaded.set(true)
  handleSimMessage(snapshot())
})

afterEach(() => {
  unmount()
  unmount = () => {}
  target?.remove()
  vi.unstubAllGlobals()
  globalThis.fetch = realFetch
  clearSim()
  health.set({ status: 'unknown' })
  loaded.set(false)
})

describe('the Sim page', () => {
  it('says the verdict in its head, and only what is not as usual', () => {
    open('/sim')
    expect(text('h1')).toEqual(['Simulator'])
    expect(text('.head .mark')[0]).toContain('checks failing')
    expect(text('.meta')[0]).toBe('1 check failing · t+200s')
    expect(text('.acts button')).toEqual(['Pause crowd', 'Refresh books'])
  })

  it('opens on the checks, the failing one first: the group that is off, its positions and net now, the violation, and a link to Truth', () => {
    open('/sim')
    expect(text('[role="tab"]')).toEqual(['Checks', 'Markets', 'Faults', 'Truth', 'Events'])
    expect(text('.check h2')).toEqual(['Net exposure settles within 5 s'])
    expect(text('.check .gname')).toEqual(['BTC'])
    expect(text('.check a.leg')).toEqual(['hl perp +9.521', 'kraken perp 0'])
    expect(text('.check .net')).toEqual(['net +9.521 of 0 ± 0.001'])
    expect(target.querySelector('.check .net .number')?.classList.contains('off')).toBe(true)
    expect(text('.check .said')).toEqual(['net 9.521 still off target 0 at the end, since t+4.43s'])
    expect([...target.querySelectorAll('.check a.leg')].map(a => a.getAttribute('href'))).toEqual([
      '/sim?tab=truth&market=hl%3Aperp%3ABTC', '/sim?tab=truth&market=kraken%3Aperp%3ABTC',
    ])
    // The count is a figure, not a link: the violations are listed right under it.
    expect(target.querySelector('.check .tally a')).toBeNull()
  })

  it('keeps what passes behind one row, and what each check means with it', async () => {
    open('/sim')
    expect(text('button.row.more')).toEqual(['1 passing'])
    expect(target.textContent).not.toContain('No self-trades')
    target.querySelector<HTMLButtonElement>('button.row.more')!.click()
    await settle()
    expect(get(page).url.searchParams.get('show')).toBe('passing')
    expect(text('.list .name')).toEqual(['No self-trades'])
    expect(text('.list .means')[0]).toContain('No order of an account trades against another order of the same account.')
  })

  it('says that all pass in one line when none fails', () => {
    const snap = snapshot()
    snap.checks.checks = snap.checks.checks.filter(c => c.status === 'pass')
    handleSimMessage(snap)
    open('/sim')
    expect(target.querySelector('.check')).toBeNull()
    expect(text('.head .mark')[0]).toContain('checks pass')
    expect(text('.meta')[0]).toBe('the one check passes · t+200s')
    expect(text('button.row.more')).toEqual(['The one check passes'])
  })

  it('shows a moved price as soon as the engine answers, ahead of the feed', async () => {
    open('/sim?tab=markets', c => c.path === '/sim/assets/BTC/mid' ? { json: asset('BTC', '60600') } : null)
    expect(text('tr.group .price')).toEqual(['60,000.0'])
    button('Move the price of BTC by +1%')?.click()
    await settle()
    expect(calls.find(c => c.method === 'POST')).toMatchObject({ path: '/sim/assets/BTC/mid', body: { move: '0.01' } })
    expect(text('tr.group .price')).toEqual(['60,600.0'])
  })

  it('says next to the asset when a move fails, and keeps the old price', async () => {
    open('/sim?tab=markets', c => c.method === 'POST' ? { status: 500, json: { detail: 'the venue is rebuilding its books' } } : null)
    button('Move the price of BTC by −1%')?.click()
    await settle()
    expect(text('tr.group [role=alert]')[0]).toContain('Could not move BTC: the venue is rebuilding its books')
    expect(text('tr.group .price')).toEqual(['60,000.0'])
  })

  it('keeps what is typed into a crowd setting while live updates arrive, and marks the book it applied', async () => {
    open('/sim?tab=markets&market=hl%3Aperp%3ABTC', c => c.method === 'PATCH' ? { json: { ...market('hl:perp:BTC', '9.521'), book: { ...BOOK, half_spread: '0.0025' } } } : null)
    const half = target.querySelector<HTMLInputElement>('.crowd input')!
    expect(half.value).toBe('1')
    half.value = '25'
    half.dispatchEvent(new Event('input', { bubbles: true }))
    handleSimMessage({ t: 'sim_state', state: { ...snapshot().state, at: 201 } })
    await settle()
    expect(target.querySelector<HTMLInputElement>('.crowd input')!.value).toBe('25')
    button('Apply')?.click()
    await settle()
    expect(calls.find(c => c.method === 'PATCH')).toMatchObject({ path: '/sim/markets/hl%3Aperp%3ABTC', body: { half_spread: '0.0025' } })
    expect(target.querySelector<HTMLInputElement>('.crowd input')!.value).toBe('25')
  })

  it('shows a fault as on, in the list and in the head as soon as it is set, and takes it off again', async () => {
    const fault: FaultData = { id: 7, label: 'preset:reject:hl:perp:BTC', added_at: 200, applied: 0, live: true, fault: {
      kind: 'reject', account: 'hl', market: 'hl:perp:BTC', method: null, stream: null, probability: 0.5, count: null, start: 0, duration: null,
      seconds: 0, jitter: 0, phase: 'request', applied: 'random', applied_after: 0, fraction: '0.5',
    } }
    open('/sim?tab=faults', c => c.method === 'POST' ? { json: fault } : c.method === 'DELETE' ? { json: null } : null)
    const cell = () => button('reject on hl:perp:BTC')
    expect(cell()?.getAttribute('aria-pressed')).toBe('false')
    cell()?.click()
    await settle()
    expect(calls.find(c => c.method === 'POST')).toMatchObject({ path: '/sim/faults', body: { label: 'preset:reject:hl:perp:BTC', fault: { kind: 'reject', probability: 0.5 } } })
    expect(cell()?.getAttribute('aria-pressed')).toBe('true')
    expect(text('.meta')[0]).toContain('1 fault live')
    expect(target.querySelector('.meta a')?.getAttribute('href')).toBe('/sim?tab=faults')
    expect(text('tr.row .set')).toEqual(['50 % of calls'])
    cell()?.click()
    await settle()
    expect(calls.find(c => c.method === 'DELETE')?.path).toBe('/sim/faults/7')
    expect(cell()?.getAttribute('aria-pressed')).toBe('false')
    expect(text('.meta')[0]).not.toContain('fault')
    expect(target.textContent).toContain('No fault is set.')
  })

  it('holds the event log while paused, counts what arrived, and shows it when asked', async () => {
    vi.stubGlobal('scrollTo', () => {})
    open('/sim?tab=events')
    expect(text('.ev .t')).toEqual(['t+2.0s', 't+1.0s'])
    button('Pause')?.click()
    await settle()
    addSimEvents([fill(3), fill(4)])
    await settle()
    expect(text('.ev .t')).toEqual(['t+2.0s', 't+1.0s'])
    expect(text('.news')).toEqual(['2 new events'])
    target.querySelector<HTMLButtonElement>('.news')?.click()
    await settle()
    expect(text('.ev .t')).toEqual(['t+4.0s', 't+3.0s', 't+2.0s', 't+1.0s'])
    expect(button('Pause')).toBeTruthy()
  })

  it('filters the log by kind and market from the URL, and offers the way out when nothing matches', async () => {
    open('/sim?tab=events&type=rejects&market=hl%3Aperp%3ABTC')
    expect(text('.ev')).toEqual([])
    expect(target.textContent).toContain('No event matches')
    button('Clear the filters')?.click()
    await settle()
    expect(get(page).url.search).toBe('?tab=events')
    expect(text('.ev .t')).toEqual(['t+2.0s', 't+1.0s'])
  })
})
