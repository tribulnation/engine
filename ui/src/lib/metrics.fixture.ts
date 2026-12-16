// Fixture of the Metrics page for `?mock=1` (dev server only): the metrics demo sim
// (20 tasks on sim_a, sim_b and sim_c, a single manager process) with two bad and three warn
// series and a few "no data" ones. Values are a pure function of time, so history, the
// summary and the live frames every 2 s agree, and it answers history requests itself.

import type { Buckets, HistoryPoint, MetricDecl, MetricHistory, MetricsSummary, SeriesKey, SeriesSummary, WindowRow } from './metrics'
import { DEFS } from './metrics.fixture.defs'
import { LOG_BOUNDS, bandOf, declLookup, erf, headline, pointValue, seriesKey } from './metricsData'
import { applyWindows, setMetricsSource, loadSummary } from './metricsStore'

/** How a series' values move: a wave plus noise, Poisson-ish counts, or a distribution. */
type Gen =
  | { k: 'gauge', base: number, amp?: number, period?: number, noise?: number, min?: number, max?: number, int?: boolean }
  | { k: 'counter', rate: number, size?: number, noise?: number }
  | { k: 'hist', dist: 'log' | 'norm', mu: number, sigma: number, rate: number, drift?: number }

type MockSeries = SeriesSummary & { gen: Gen, decl: MetricDecl }

const ACCOUNTS = ['sim_a', 'sim_b', 'sim_c']
const COINS = ['btc', 'eth', 'sol']
const mkt = (a: string, c: string) => `${a}:perp:${c.toUpperCase()}`
const SPARK = 900
const Z = { p50: 0, p90: 1.2816, p99: 2.3263 }

/** Deterministic noise in [0, 1) per series and window. */
function rnd(id: number, w: number): number {
  let h = (id * 374761393 + Math.floor(w) * 668265263) | 0
  h = Math.imul(h ^ (h >>> 13), 1274126177)
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296
}

const wave = (t: number, period: number, id: number) => Math.sin((2 * Math.PI * t) / period + id)

/** The hist distribution's centre at `t`. */
function centre(g: Extract<Gen, { k: 'hist' }>, id: number, t: number, step: number): number {
  const drift = g.drift ?? 0.25
  const offset = g.dist === 'log' ? (rnd(id, 1) - 0.5) * 0.6 : 0
  return g.mu + offset + drift * wave(t, 1800, id) + (rnd(id, t / step) - 0.5) * drift * 0.8
}

function pointAt(s: MockSeries, ts: number, step: number, part = 1): HistoryPoint | null {
  const g = s.gen, id = s.id, r = rnd(id, ts / step)
  if (g.k === 'gauge') {
    const amp = g.amp ?? 0, noise = g.noise ?? 0
    const clamp = (v: number) => { const c = Math.min(g.max ?? Infinity, Math.max(g.min ?? -Infinity, v)); return g.int ? Math.round(c) : c }
    const v = clamp(g.base + amp * wave(ts, g.period ?? 1200, id) + noise * (r - 0.5) * 2)
    const spread = noise * 0.7 + Math.abs(amp) * 0.05
    return [ts, Math.round(step / 2), v, clamp(v - spread * r), clamp(v + spread * (1 - r)), v, null, null, null]
  }
  if (g.k === 'counter') {
    const expect = g.rate * step * part * (1 + (g.noise ?? 0.3) * (r - 0.5) * 2)
    const n = Math.floor(expect + rnd(id + 7, ts / step))
    const size = g.size ?? 1
    return [ts, n, n ? size : 0, n ? size : null, n ? size : null, n ? size : null, null, null, null]
  }
  const c = centre(g, id, ts, step)
  const q = (z: number) => (g.dist === 'log' ? Math.exp(c + z * g.sigma) : c + z * g.sigma)
  const n = Math.max(1, Math.round(g.rate * step * part))
  const mean = g.dist === 'log' ? Math.exp(c + g.sigma ** 2 / 2) : c
  return [ts, n, mean, q(-2.5), q(Math.min(3.1, 2 + Math.log10(n))), q((r - 0.5) * 2), q(Z.p50), q(Z.p90), q(Z.p99)]
}

/** Merged buckets over `[from, to]`: the distribution at a few instants, weighted by count. */
function bucketsOf(s: MockSeries, from: number, to: number): Buckets | null {
  const g = s.gen
  if (g.k !== 'hist') return null
  const [lo, hi] = s.decl.range ?? [0, 0]
  const bounds = s.decl.unit === 's' ? LOG_BOUNDS : Array.from({ length: 61 }, (_, i) => lo + ((hi - lo) * i) / 60)
  const counts = new Array(bounds.length + 1).fill(0)
  const total = g.rate * (to - from)
  for (let k = 0; k < 16; k++) {
    const c = centre(g, s.id, from + ((to - from) * (k + 0.5)) / 16, 60)
    const cdf = (x: number) => {
      const z = g.dist === 'log' ? (x > 0 ? (Math.log(x) - c) / g.sigma : -Infinity) : (x - c) / g.sigma
      return 0.5 * (1 + erf(z / Math.SQRT2))
    }
    let prev = 0
    bounds.forEach((b, i) => { const p = cdf(b); counts[i] += ((p - prev) * total) / 16; prev = p })
    counts[bounds.length] += ((1 - prev) * total) / 16
  }
  return { bounds, counts: counts.map(Math.round) }
}

let all: MockSeries[] = []

/** A series of `name` for task `process/id` (or process scope without an id), emitted by the manager. */
function add(name: string, process: string, id: string | null, gen: Gen, labels: Partial<Pick<SeriesSummary, 'account' | 'venue' | 'market' | 'extra' | 'quote'>> = {}) {
  const metric = DEFS.some(d => d.id === `${process}:${name}`) ? `${process}:${name}` : name
  const found = declLookup(DEFS)({ metric })
  if (!found) throw new Error(`fixture: no decl ${metric}`)
  all.push({
    id: all.length + 1, metric, host: 'manager', process: id ? process : null, task: id ? `${process}/${id}` : null, account: labels.account ?? null,
    venue: labels.venue ?? null, market: labels.market ?? null, extra: labels.extra ?? null, quote: labels.quote ?? null,
    bands: found.decl.bands, every: found.decl.every ?? null, range: found.decl.range ?? null, flag: null, clip: null,
    kind: found.decl.kind, value: null, p99: null, band: null, spark: [], gen, decl: found.decl,
  })
}

function build() {
  all = []
  const lag = { k: 'hist', dist: 'log', rate: 50 } as const
  add('proc.loop_lag', 'manager', null, { ...lag, mu: Math.log(0.0012), sigma: 0.9, drift: 0.4 })
  add('proc.cpu', 'manager', null, { k: 'gauge', base: 0.23, amp: 0.06, noise: 0.04, min: 0 })
  add('proc.rss', 'manager', null, { k: 'gauge', base: 410 * 2 ** 20, amp: 12 * 2 ** 20, period: 5400, noise: 2 * 2 ** 20 })
  add('proc.gc_pause', 'manager', null, { k: 'hist', dist: 'log', rate: 0.2, mu: Math.log(0.0006), sigma: 0.7 })
  add('metrics.dropped', 'manager', null, { k: 'counter', rate: 0 })

  const tasks: [string, string, string, string | null][] = []
  for (const c of COINS) {
    tasks.push(['hedger', c, 'sim_b', mkt('sim_b', c)], ['market-maker', c, 'sim_a', mkt('sim_a', c)], ['twap', c, 'sim_c', mkt('sim_c', c)])
  }
  for (const a of ['sim_a', 'sim_b']) tasks.push(['orders', a, a, null])
  for (const a of ACCOUNTS) tasks.push(['account', a, a, null], ['risk-watch', a, a, null])
  for (const c of COINS) tasks.push(['depth-listener', c, 'sim_b', mkt('sim_b', c)])

  for (const [p, id, account, market] of tasks) {
    const flaky = p === 'market-maker' && id === 'eth'
    const busy = p.startsWith('multi-')
    add('task.up', p, id, { k: 'gauge', base: 1, min: 0, max: 1 })
    add('task.restarts', p, id, { k: 'counter', rate: flaky ? 3.4 / 3600 : 0 })
    add('task.errors', p, id, { k: 'counter', rate: flaky ? 3.4 / 3600 : 0 })
    add('task.log_warnings', p, id, { k: 'counter', rate: busy ? 0.01 : 0.001 })
    add('task.log_errors', p, id, { k: 'counter', rate: flaky ? 0.004 : 0 })
    add('task.loop_time', p, id, { k: 'hist', dist: 'log', rate: busy ? 4 : 1, mu: Math.log(busy ? 0.0021 : 0.0006), sigma: 0.8, drift: 0.3 })
    add('task.handler_time', p, id, { k: 'hist', dist: 'log', rate: busy ? 12 : 3, mu: Math.log(0.0003), sigma: 0.7 })
    add('task.inbox_depth', p, id, { k: 'gauge', base: busy ? 3 : 0.4, amp: busy ? 2 : 0.3, noise: 1.5, min: 0, int: true })
    add('task.inbox_overflows', p, id, { k: 'counter', rate: 0 })
    if (!busy || !market) continue
    const L = { account, venue: 'sim', market }
    const quoting = p === 'market-maker'
    add('venue.placed', p, id, { k: 'counter', rate: quoting ? 0.35 : 0.08 }, L)
    add('venue.replaced', p, id, { k: 'counter', rate: quoting ? 1.1 : 0 }, L)
    add('venue.cancelled', p, id, { k: 'counter', rate: quoting ? 0.3 : 0.01 }, L)
    add('venue.calls', p, id, { k: 'counter', rate: quoting ? 2 : 0.35 }, L)
    const slow = account === 'sim_c'
    add('venue.write_rtt', p, id, { k: 'hist', dist: 'log', rate: 1, mu: Math.log(slow ? 0.06 : 0.024), sigma: slow ? 0.85 : 0.6, drift: 0.15 }, L)
    add('venue.read_rtt', p, id, { k: 'hist', dist: 'log', rate: 0.25, mu: Math.log(0.012), sigma: 0.4 }, L)
    add('venue.errors', p, id, { k: 'counter', rate: 0.0005 }, L)
    add('venue.rate_limited', p, id, { k: 'counter', rate: 0 }, L)
    add('venue.rejected', p, id, { k: 'counter', rate: quoting ? 0.007 : 0.002 }, L)
  }

  for (const a of ACCOUNTS) {
    for (const c of COINS) {
      const L = { account: a, market: mkt(a, c) }
      if (a !== 'sim_c') { // no Orders runs for sim_c: its fills stay "no data"
        add('fills', 'orders', a, { k: 'counter', rate: a === 'sim_a' ? 0.05 : 0.04 }, L)
        add('fill.notional', 'orders', a, { k: 'counter', rate: 0.05, size: c === 'btc' ? 600 : 240 }, { ...L, quote: 'USDT' })
        add('fill.lag', 'orders', a, { k: 'hist', dist: 'log', rate: 0.05, mu: Math.log(0.02), sigma: 0.45 }, L)
        add('fill_feed.down_s', 'orders', a, { k: 'gauge', base: 0, min: 0 }, L)
      }
      if (a === 'sim_b') add('book.age', 'depth-listener', c, { k: 'gauge', base: 0.4, amp: 0.2, noise: 0.2, min: 0 }, { market: L.market })
    }
    const stale = a === 'sim_b'
    add('collateral.age', 'account', a, { k: 'gauge', base: stale ? 14 : 0.6, amp: stale ? 3 : 0.2, noise: 0.3, min: 0 }, { account: a, market: `${a}:${a}:USDT` })
    add('collateral.margin_ratio', 'risk-watch', a, { k: 'gauge', base: a === 'sim_b' ? 0.56 : 0.21, amp: 0.02, noise: 0.006 }, { account: a, market: `${a}:perp` })
  }

  const reasons = ['warmup', 'hedge_gate', 'stale_book']
  for (const c of COINS) {
    add('unhedged_quote', 'hedger', c, { k: 'gauge', base: c === 'eth' ? -1500 : 260, amp: c === 'eth' ? 380 : 120, noise: 90 }, { quote: 'USDT' })
    add('quote_edge', 'market-maker', c, { k: 'hist', dist: 'norm', rate: 1.2, mu: c === 'sol' ? 4.4 : 3.1, sigma: 2.2, drift: 0.5 })
    add('fill_edge', 'market-maker', c, { k: 'hist', dist: 'norm', rate: 0.05, mu: 8.0, sigma: 3.1, drift: 0.6 })
    add('cancel_race', 'market-maker', c, { k: 'hist', dist: 'norm', rate: 0.004, mu: 0.02, sigma: 0.02 })
    add('quoting', 'market-maker', c, { k: 'gauge', base: c === 'eth' ? 0.8 : 0.97, noise: c === 'eth' ? 0.2 : 0.03, min: 0, max: 1 })
    for (const r of reasons) {
      add('paused', 'market-maker', c, { k: 'gauge', base: r === 'warmup' ? 0.02 : c === 'eth' && r === 'hedge_gate' ? 0.15 : 0.005, noise: 0.01, min: 0, max: 1 }, { extra: r })
      add('pauses', 'market-maker', c, { k: 'counter', rate: r === 'warmup' ? 0.0005 : c === 'eth' && r === 'hedge_gate' ? 0.006 : 0.0008 }, { extra: r })
    }
  }
}

const now = () => Date.now() / 1000
const floorTo = (t: number, step: number) => Math.floor(t / step) * step

const NO_DATA: Record<string, string> = {
  'worker.rpc': 'single process: no workers (daemon.workers = 0, or sim)',
  'worker.replica': 'single process: no workers (daemon.workers = 0, or sim)',
}

/** A series' value and band from a window, as the API computes them. */
function stateOf(s: MockSeries, p: HistoryPoint | null) {
  const on = headline(s.decl)
  const value = p && pointValue(p, on, 10)
  // Counters: the API's rate is over the last minute; the fixture uses the steady rate so rare events still show.
  const v = s.gen.k === 'counter' ? s.gen.rate * (s.gen.size ?? 1) * (0.9 + 0.2 * rnd(s.id, Date.now() / 60000)) : value
  return { value: v, stat: on, p99: p?.[8] ?? null, band: bandOf(v, s.decl.bands), stale: false }
}

function summary(): MetricsSummary {
  const t = now(), open = floorTo(t, 10)
  const series: SeriesSummary[] = all.map(s => {
    const { gen: _g, decl: _d, ...base } = s
    const spark: [number, number | null][] = []
    for (let ts = open - SPARK + 10; ts < open; ts += 10) {
      const p = pointAt(s, ts, 10)
      spark.push([ts, p && pointValue(p, headline(s.decl), 10)])
    }
    return { ...base, spark, ...stateOf(s, pointAt(s, open - 10, 10)) }
  })
  const seen = new Set(all.map(s => s.metric))
  const defs = DEFS.map(d => ({ ...d, no_data: seen.has(d.id) ? null : NO_DATA[d.id] ?? 'no data yet' }))
  return { now: t, step: 10, state: 'ok', hosts: ['manager'], defs, series }
}

async function history(k: SeriesKey, from: number, to: number): Promise<MetricHistory> {
  const s = all.find(x => seriesKey(x) === seriesKey(k))
  const span = to - from
  const tier = span / 10 <= 600 ? 10 : span / 60 <= 600 * 3 ? 60 : 3600
  const step = tier * Math.max(1, Math.ceil(span / tier / 600))
  const points: HistoryPoint[] = []
  if (s) for (let ts = floorTo(from, step); ts < to; ts += step) {
    const p = pointAt(s, ts, step)
    if (p) points.push(p)
  }
  await new Promise(r => setTimeout(r, 120))
  return { metric: k.metric, step, from, to, points, buckets: s ? bucketsOf(s, from, to) : null }
}

/** The open and the last closed 10 s window of every series. */
function frame(): WindowRow[] {
  const t = now(), open = floorTo(t, 10)
  return all.map(s => {
    const closed = pointAt(s, open - 10, 10)
    return { id: s.id, closed, open: pointAt(s, open, 10, Math.max(0.2, (t - open) / 10)), ...stateOf(s, closed) }
  })
}

/** Serve the Metrics page from the fixture: summary, history, and a frame every 2 s. */
export function startMetricsMock(): { destroy(): void } {
  build()
  setMetricsSource({ summary: async () => summary(), history })
  loadSummary()
  const timer = setInterval(() => applyWindows(now(), frame()), 2000)
  return { destroy: () => clearInterval(timer) }
}
