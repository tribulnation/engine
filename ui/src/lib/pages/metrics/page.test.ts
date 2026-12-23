// @vitest-environment jsdom
// Metrics as the reader gets it: what is out of band, then the engine's own figures, a line each; the rest a tab away.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import Metrics from '../../../routes/metrics/+page.svelte'
import type { MetricDecl, MetricsSummary, SeriesSummary } from '$lib/metrics'
import { metricsSummary } from '$lib/metricsStore'
import { loaded, setTasks } from '$lib/stores'
import { mount, settle } from '$lib/testing'
import type { Task } from '$lib/types'

// The open page, as the router would hold it.
const page = vi.hoisted(() => {
  type Page = { url: URL, params: Record<string, string> }
  let value: Page = { url: new URL('http://engine/metrics'), params: {} }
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
// The chart library measures the screen as it loads; no chart is drawn here.
vi.mock('uplot', () => ({ default: class {} }))

const decl = (o: Partial<MetricDecl>): MetricDecl => ({
  id: 'x', kind: 'gauge', unit: 'count', labels: [], explain: null, bands: null, def_hash: 'h', group: 'engine', ...o, name: o.name ?? o.id ?? 'x',
})
let ids = 0
const series = (o: Partial<SeriesSummary>): SeriesSummary => ({
  id: ++ids, metric: 'x', host: 'manager', task: null, account: null, venue: null, market: null, value: null, p99: null, band: null, spark: [], ...o,
})
const lag = { on: 'p99', warn: 0.05, bad: 0.25, worse: 'higher' } as const
const summary = (): MetricsSummary => ({
  now: 0, hosts: ['manager'],
  defs: [
    decl({ id: 'proc.loop_lag', kind: 'histogram', unit: 's', bands: lag }),
    decl({ id: 'proc.rss', unit: 'bytes' }),
    decl({ id: 'worker.rpc', kind: 'histogram', unit: 's', no_data: 'single process' }),
    decl({ id: 'task.loop_time', group: 'tasks', kind: 'histogram', unit: 's', bands: lag }),
    decl({ id: 'venue.placed', group: 'venues', kind: 'counter', labels: ['account', 'venue', 'market'] }),
  ],
  series: [
    series({ metric: 'proc.loop_lag', value: 0.0258, band: 'ok', bands: lag }),
    series({ metric: 'proc.rss', value: 219 * 2 ** 20 }),
    series({ metric: 'task.loop_time', task: 'quote/btc', value: 0.4, band: 'bad', bands: lag }),
    series({ metric: 'task.loop_time', task: 'quote/eth', value: 0.002, band: 'ok', bands: lag }),
    series({ metric: 'venue.placed', task: 'quote/btc', account: 'a', market: 'a:perp:BTC', value: 0.5 }),
  ],
})
const task = (key: string): Task => ({
  process: key.split('/')[0], id: key.split('/')[1], key, status: 'running', params: {}, attempt: 1, start: 1,
  stop_reason: null, error: null, traceback: null, started_at: null, stopped_at: null,
})

let target: HTMLElement
let unmount: () => void = () => {}

function open(path: string) {
  page.set({ url: new URL(path, 'http://engine'), params: {} })
  const m = mount(Metrics, {})
  target = m.target
  unmount = () => m.component.$destroy()
}
const text = (sel: string) => [...target.querySelectorAll(sel)].map(e => e.textContent?.trim().replace(/\s+/g, ' '))

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} })
  vi.mocked(goto).mockReset().mockImplementation(async url => page.set({ url: new URL(String(url), 'http://engine'), params: {} }))
  ids = 0
  setTasks([task('quote/btc'), task('quote/eth')])
  metricsSummary.set(summary())
})

afterEach(() => {
  unmount()
  unmount = () => {}
  target?.remove()
  vi.unstubAllGlobals()
  metricsSummary.set(null)
  setTasks([])
  loaded.set(false)
})

describe('the Metrics page', () => {
  it('opens on what is out of band and the engine\'s own figures, a line each, figure and unit apart', async () => {
    open('/metrics')
    await settle()
    expect(text('h1')).toEqual(['Metrics'])
    expect(text('.out .name')).toEqual(['quote/btc'])
    expect(text('.out .of')).toEqual(['Loop time p99'])
    expect(text('[role="tabpanel"] a.row .name')).toEqual(['Event loop lag p99', 'Memory'])
    expect([...target.querySelectorAll('[role="tabpanel"] a.row .fig')].map(f => [f.querySelector('.n')?.textContent, f.querySelector('.u')?.textContent])).toEqual([['25.8', 'ms'], ['219', 'MB']])
    // Nothing about venues or accounts until its tab is asked for.
    expect(target.textContent).not.toContain('Orders placed')
  })

  it('keeps the other metrics a tab away, and what has no figure behind one row', async () => {
    open('/metrics')
    await settle()
    expect(text('[role="tab"]')).toEqual(['Engine', 'Tasks', 'Venues'])
    expect(text('button.row.more').at(-1)).toBe('1 without data')
    expect(target.textContent).not.toContain('Worker call')
    ;[...target.querySelectorAll<HTMLButtonElement>('[role="tab"]')].find(b => b.textContent?.trim() === 'Venues')!.click()
    await settle()
    expect(get(page).url.searchParams.get('group')).toBe('venues')
    expect(text('[role="tabpanel"] a.row .name')).toEqual(['Orders placed'])
  })

  it('opens a metric from its line, on its worst series, and comes back to the tab it left', async () => {
    open('/metrics?group=tasks')
    await settle()
    const line = target.querySelector<HTMLAnchorElement>('[role="tabpanel"] a.row')!
    expect(line.getAttribute('href')).toBe('/metrics?metric=task.loop_time&series=3&group=tasks')
    expect(line.querySelector('.mark')?.textContent).toContain('bad')
  })

  it('says so when the engine keeps no metrics', async () => {
    metricsSummary.set({ ...summary(), state: 'disabled' })
    open('/metrics')
    await settle()
    expect(target.textContent).toContain('Metrics are switched off')
    expect(target.querySelector('[role="tab"]')).toBeNull()
  })
})
