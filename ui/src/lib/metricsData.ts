// Pure helpers for the Metrics page: formatting by unit, bands, headline values, sections,
// filters, live appends and sparkline paths. No stores, no requests.

import type {
  BandOn, BandState, Bands, Buckets, DiagramDecl, HistoryPoint, MetricDecl, SeriesSummary, Template, Unit,
  WindowRow,
} from './metrics'
import { PAGES, withQuery } from './routes'
import { displayName } from './utils'

/** A number split for display: the figure and its unit suffix. */
export type Parts = { n: string, u: string }

/** Three significant digits without trailing zeros: 4.2, 23, 410, 12345. */
function fixed(v: number): string {
  const a = Math.abs(v)
  if (a === 0) return '0'
  if (a >= 1000) return v.toFixed(0)
  return String(Number(v.toPrecision(3)))
}

function scaled(v: number, steps: [number, string][]): Parts {
  const a = Math.abs(v)
  if (a === 0) return { n: '0', u: '' }
  for (const [f, u] of steps) if (a >= f) return { n: fixed(v / f), u }
  const [f, u] = steps[steps.length - 1]
  return { n: fixed(v / f), u }
}

/** `v` in `unit`, split into figure and suffix; `quote` names the currency of a `quote` amount. */
export function fmtParts(v: number | null | undefined, unit: Unit, quote?: string | null): Parts {
  if (v === null || v === undefined || !Number.isFinite(v)) return { n: '—', u: '' }
  switch (unit) {
    case 's': return scaled(v, [[1, 's'], [1e-3, 'ms'], [1e-6, 'µs']])
    case 'bytes': return scaled(v, [[2 ** 30, 'GB'], [2 ** 20, 'MB'], [2 ** 10, 'kB'], [1, 'B']])
    case 'quote': {
      // `1.2k USDT`: the scale stays with the figure, the currency is the unit.
      const p = scaled(v, [[1e6, 'M'], [1e3, 'k'], [1, '']])
      return { n: p.n.replace('-', '−') + p.u, u: quote === undefined ? '' : quote || 'quote?' }
    }
    case 'ratio': return { n: fixed(v * 100), u: '%' }
    case 'bps': return { n: fixed(v), u: 'bps' }
    case 'bool': return { n: v >= 0.5 ? 'yes' : 'no', u: '' }
    default: return { n: fixed(v), u: '' }
  }
}

/** `v` in `unit` as one string. */
export function fmtValue(v: number | null | undefined, unit: Unit, quote?: string | null): string {
  const p = fmtParts(v, unit, quote)
  return p.u ? `${p.n} ${p.u}` : p.n
}

/** What the engine's own metrics are called on the page; their ids stay on hover and in "About". */
const NAMES: Record<string, string> = {
  'proc.loop_lag': 'Event loop lag',
  'proc.cpu': 'CPU',
  'proc.rss': 'Memory',
  'proc.gc_pause': 'GC pause',
  'worker.rpc': 'Worker call',
  'worker.replica': 'Replica delay',
  'metrics.dropped': 'Dropped values',
  'stacks.status': 'Stacks by status',
  'task.up': 'Running',
  'task.restarts': 'Restarts',
  'task.errors': 'Failed attempts',
  'task.log_warnings': 'Log warnings',
  'task.log_errors': 'Log errors',
  'task.loop_time': 'Loop time',
  'task.handler_time': 'Handler time',
  'task.inbox_depth': 'Inbox depth',
  'task.inbox_overflows': 'Inbox overflows',
  'venue.calls': 'Venue calls',
  'venue.placed': 'Orders placed',
  'venue.replaced': 'Orders replaced',
  'venue.cancelled': 'Orders cancelled',
  'venue.errors': 'Venue errors',
  'venue.rate_limited': 'Rate limited',
  'venue.rejected': 'Orders rejected',
  'venue.write_rtt': 'Write round trip',
  'venue.read_rtt': 'Read round trip',
  'fills': 'Fills',
  'fill.notional': 'Traded value',
  'fill.lag': 'Fill lag',
  'fill.lag_skewed': 'Fills ahead of venue time',
  'fill_feed.down_s': 'Fill feed down',
  'collateral.age': 'Collateral age',
  'collateral.margin_ratio': 'Margin used',
  'book.age': 'Book age',
}

/** A metric's name in words: the engine's own by the list above, a strategy's from its declared name (`quote_edge` reads "Quote edge"). */
export function metricName(d: Pick<MetricDecl, 'id' | 'name'>): string {
  return NAMES[d.id] ?? displayName(d.name.replace(/\./g, '_'))
}

/** The page of one metric, on one of its series when `series` is given; `range` and `q` keep the view the link leaves. */
export function metricHref(metric: string, series?: number | null, keep: { range?: string, q?: string } = {}): string {
  return withQuery(PAGES.metrics, { metric, series, range: keep.range === 'live' ? null : keep.range, q: keep.q })
}

export type Period = 's' | 'min' | 'h'
const PERIOD: Record<Period, number> = { s: 1, min: 60, h: 3600 }

/** The most readable period for a per-second rate; pass the largest of a group so they read alike. */
export function periodOf(perSec: number): Period {
  const a = Math.abs(perSec)
  return a >= 1 ? 's' : a * 60 >= 1 || a === 0 ? 'min' : 'h'
}

/** A per-second rate in `period`, or the most readable one: `/s`, `/min` or `/h`. */
export function fmtRate(perSec: number | null | undefined, unit: Unit = 'count', period?: Period, quote?: string | null): Parts {
  if (perSec === null || perSec === undefined || !Number.isFinite(perSec)) return { n: '—', u: '' }
  const p0: Period = period ?? periodOf(perSec)
  const [f, per] = [PERIOD[p0], `/${p0}`]
  const p = unit === 'count' ? { n: fixed(perSec * f), u: '' } : fmtParts(perSec * f, unit, quote)
  return { n: p.n, u: (p.u ? p.u : '') + per }
}

/** The stat a card leads with: the banded one, else rate, the mean of a bool gauge (share of time), last or a quantile by kind. */
export function headline(d: Pick<MetricDecl, 'kind' | 'unit' | 'bands'>): BandOn {
  if (d.bands) return d.bands.on
  if (d.kind === 'counter') return 'rate'
  if (d.kind === 'gauge') return d.unit === 'bool' ? 'mean' : 'last'
  return 'p99'
}

/** How a headline reads in a label: `p99`, `rate`, … (`last` and `mean` read as nothing). */
export function statLabel(on: BandOn): string {
  return on === 'last' ? '' : on === 'mean' ? 'avg' : on === 'rate' ? '' : on
}

/** Format a headline value: counters as rates, a bool gauge's mean as a share, the rest in their unit. */
export function fmtStat(v: number | null | undefined, d: Pick<MetricDecl, 'kind' | 'unit' | 'bands'>, period?: Period, quote?: string | null): Parts {
  const on = headline(d)
  if (on === 'rate') return fmtRate(v, d.unit, period, quote)
  if (on === 'mean' && d.unit === 'bool') return fmtParts(v, 'ratio')
  return fmtParts(v, d.unit, quote)
}

/** One unit and one number of decimals for the values of one metric, so a column of them lines up and compares. */
export type Scale = {
  /** The unit they share: `ms`, `/min`, `%`; empty for a plain count */
  unit: string
  /** What a stored value is multiplied by to give its figure in `unit` (1 for yes/no) */
  mul: number
  /** A value as its figure alone: `40.4`; `–` for none, `<0.1` for one that would round to nothing */
  n(v: number | null | undefined): string
}

const UNIT_STEPS: Partial<Record<Unit, [number, string][]>> = {
  s: [[1, 's'], [1e-3, 'ms'], [1e-6, 'µs']],
  bytes: [[2 ** 30, 'GB'], [2 ** 20, 'MB'], [2 ** 10, 'kB'], [1, 'B']],
  quote: [[1e6, 'M'], [1e3, 'k'], [1, '']],
}

/**
 * The scale that fits `values` of a metric (headline values, per second for rates): the largest sets the unit and the
 * decimals. `per` sets a rate's period instead, where a page reads one rate in several places.
 */
export function scaleOf(d: Pick<MetricDecl, 'kind' | 'unit' | 'bands'>, values: (number | null | undefined)[], quote?: string | null, per?: Period): Scale {
  const on = headline(d)
  if (d.unit === 'bool' && on !== 'mean') return { unit: '', mul: 1, n: v => fmtParts(v, 'bool').n }
  const nums = values.filter((v): v is number => v !== null && v !== undefined && Number.isFinite(v))
  let top = Math.max(0, ...nums.map(Math.abs))
  let mul = 1, unit = ''
  const period = on === 'rate' ? per ?? periodOf(top) : null
  if (period) mul = PERIOD[period]
  if (d.unit === 'ratio' || d.unit === 'bool') { mul *= 100; unit = '%' }
  if (d.unit === 'bps') unit = 'bps'
  const steps = UNIT_STEPS[d.unit]
  if (steps) {
    const [f, u] = steps.find(([f]) => top * mul >= f) ?? steps[steps.length - 1]
    mul /= f
    unit = d.unit === 'quote' ? [u, quote].filter(Boolean).join(' ') : u
  }
  if (period) unit += `/${period}`
  top *= mul
  const whole = nums.every(v => Math.abs(v * mul - Math.round(v * mul)) < 1e-9)
  const decimals = whole || top >= 100 ? 0 : top >= 10 ? 1 : 2
  return {
    unit,
    mul,
    n(v) {
      if (v === null || v === undefined || !Number.isFinite(v)) return '–'
      if (v === 0) return '0'
      const text = (v * mul).toFixed(decimals)
      return Number(text) === 0 ? `<${(10 ** -decimals).toFixed(decimals)}` : text.replace('-', '−')
    },
  }
}

/**
 * Axis ticks between `lo` and `hi` (stored values) that are round in the scale's unit: 0, 50, 100 MB, not 47.7 MB.
 * About `count` of them; each as its stored value and its label without the unit.
 */
export function ticksOf(lo: number, hi: number, mul: number, count = 4): { at: number, label: string }[] {
  const [a, b] = [lo * mul, hi * mul]
  if (!(b > a)) return []
  const rough = (b - a) / count
  const pow = 10 ** Math.floor(Math.log10(rough))
  const step = [1, 2, 5, 10].map(m => m * pow).find(x => x >= rough) ?? 10 * pow
  const decimals = Math.max(0, -Math.floor(Math.log10(step) + 1e-9))
  const out: { at: number, label: string }[] = []
  for (let i = Math.ceil(a / step - 1e-9); i * step <= b + step * 1e-9; i++) {
    out.push({ at: (i * step) / mul || 0, label: (i * step).toFixed(decimals).replace('-', '−') })
  }
  return out
}

/** A limit of a band: the state a value is in from there on. */
export type Limit = { state: 'warn' | 'bad', at: number }

/** The limits a metric is held against, warn before bad; none without bands or while a task has not resolved them. */
export function limitsOf(b: Bands | null | undefined): Limit[] {
  if (!b) return []
  const all: [Limit['state'], number | null][] = [['warn', b.warn], ['bad', b.bad]]
  return all.flatMap(([state, at]) => (at === null ? [] : [{ state, at }]))
}

/** How a limit reads before its figure: "warn from", "bad under" where lower is worse, "warn beyond ±" for |value|. */
export function limitLead(b: Bands, state: Limit['state']): string {
  return `${state} ${b.abs ? 'beyond ±' : b.worse === 'higher' ? 'from ' : 'under '}`
}

const P = { n: 1, mean: 2, min: 3, max: 4, last: 5, p50: 6, p90: 7, p99: 8 } as const

/** One stat of a history point; `rate` is per second over a window of `step` seconds. */
export function pointValue(p: HistoryPoint, on: BandOn, step: number): number | null {
  if (on === 'rate') return p[2] === null ? null : (p[1] * p[2]) / step
  return p[P[on]]
}

/** The band a value falls in, or null without bands, thresholds (per instance) or a value. */
export function bandOf(v: number | null | undefined, b: Bands | null | undefined): BandState | null {
  if (!b || (b.warn === null && b.bad === null) || v === null || v === undefined || !Number.isFinite(v)) return null
  const x = b.abs ? Math.abs(v) : v
  const worse = (t: number | null) => t !== null && (b.worse === 'higher' ? x >= t : x <= t)
  return worse(b.bad) ? 'bad' : worse(b.warn) ? 'warn' : 'ok'
}

/** Bands with a known `bad` (a definition's per-instance ones are null until a series resolves them).
 *  A bad-only band (no warn zone) gets `warn = bad` and `noWarn`, so drawings show no warn zone. */
export type ResolvedBands = Bands & { warn: number, bad: number, noWarn: boolean }

export function resolvedBands(b: Bands | null | undefined): ResolvedBands | null {
  if (!b || b.bad === null) return null
  return { ...b, bad: b.bad, warn: b.warn ?? b.bad, noWarn: b.warn === null }
}

/** The thresholds a drawing marks: warn (unless bad-only), then bad. */
export function thresholds(b: ResolvedBands): [number, 'warn' | 'bad'][] {
  return b.noWarn ? [[b.bad, 'bad']] : [[b.warn, 'warn'], [b.bad, 'bad']]
}

/** A moving average over `n` points (gaps skipped), to calm spiky counter sparklines. */
export function smooth(values: (number | null)[], n: number): (number | null)[] {
  if (n <= 1) return values
  return values.map((v, i) => {
    if (v === null) return null
    const win = values.slice(Math.max(0, i - n + 1), i + 1).filter((x): x is number => x !== null)
    return win.reduce((a, b) => a + b, 0) / win.length
  })
}

/** Required bindings per engine template. */
export const TEMPLATES: Record<Template, string[]> = {
  distance: ['a', 'b'],
  ratio: ['part', 'whole', 'window'],
  latency: ['start', 'end'],
  histogram: [],
  rate: ['event', 'window'],
  level: [],
}

/** The diagram to draw: the declared one if the template is known, else one by kind; null means text only. */
export function diagramOf(d: Pick<MetricDecl, 'kind' | 'bands'> & { explain: { diagram?: DiagramDecl | null } | null }): DiagramDecl | null {
  const decl = d.explain?.diagram
  if (decl) return decl.template in TEMPLATES ? decl : null
  if (d.kind === 'histogram') return { template: 'histogram', bindings: {} }
  if (d.kind === 'counter') return { template: 'rate', bindings: { event: 'event', window: '1 min' } }
  if (d.bands) return { template: 'level', bindings: {} }
  return null
}

/** A stable key per series label set. */
export function seriesKey(s: Pick<SeriesSummary, 'metric' | 'host' | 'task' | 'account' | 'venue' | 'market' | 'extra'>): string {
  return [s.metric, s.host, s.task ?? '', s.account ?? '', s.venue ?? '', s.market ?? '', s.extra ?? ''].join('|')
}

/** A series' definition by id, and whether it is a plug-in. */
export type DeclLookup = (s: Pick<SeriesSummary, 'metric'>) => { decl: MetricDecl, plugin: boolean } | null

export function declLookup(defs: MetricDecl[]): DeclLookup {
  const byId = new Map(defs.map(d => [d.id, d]))
  return s => {
    const d = byId.get(s.metric)
    return d ? { decl: d, plugin: d.group === 'plugin' } : null
  }
}


/**
 * Merge live windows into fetched history: a window replaces the point with its timestamp
 * (the open window grows), newer ones append, and points before `from` drop. `closedOnly`
 * skips open windows (a counter's partial window would dip).
 */
export function appendWindows(points: HistoryPoint[], rows: WindowRow[], series: number, from: number, closedOnly = false): HistoryPoint[] {
  const row = rows.find(r => r.id === series)
  const mine = row ? [row.closed, closedOnly ? null : row.open].filter((p): p is HistoryPoint => !!p) : []
  if (!mine.length) return points
  const byTs = new Map<number, HistoryPoint>()
  for (const p of points) if (p[0] >= from) byTs.set(p[0], p)
  for (const p of mine) if (p[0] >= from) byTs.set(p[0], p)
  return [...byTs.values()].sort((a, b) => a[0] - b[0])
}

/** The `q` quantile of merged buckets (upper bound of the bucket holding the rank), or null when empty. */
export function bucketQuantile(b: Buckets, q: number): number | null {
  const total = b.counts.reduce((x, y) => x + y, 0)
  if (!total) return null
  const rank = Math.max(Math.ceil(q * total), 1)
  let seen = 0
  for (let i = 0; i < b.counts.length; i++) {
    seen += b.counts[i]
    if (seen >= rank) return b.bounds[Math.min(i, b.bounds.length - 1)]
  }
  return b.bounds[b.bounds.length - 1]
}

/** The buckets between the first and last non-empty slot, as `[lo, hi, count]`. */
export function bucketBars(b: Buckets): [number, number, number][] {
  const first = b.counts.findIndex(c => c > 0)
  if (first < 0) return []
  let last = b.counts.length - 1
  while (b.counts[last] === 0) last--
  const out: [number, number, number][] = []
  for (let i = first; i <= last; i++) {
    const hi = b.bounds[Math.min(i, b.bounds.length - 1)]
    const lo = i === 0 ? hi - (b.bounds[1] - b.bounds[0]) : b.bounds[i - 1]
    out.push([lo, i >= b.bounds.length ? hi + (hi - lo) : hi, b.counts[i]])
  }
  return out
}

/** An SVG path through `values` in a `w`×`h` box; gaps (null) break the line. Null when nothing to draw. */
export function sparkPath(values: (number | null)[], w: number, h: number, pad = 1.5): string | null {
  const nums = values.filter((v): v is number => v !== null && Number.isFinite(v))
  if (!nums.length) return null
  let lo = Math.min(...nums), hi = Math.max(...nums)
  if (hi === lo) { lo -= 1; hi += 1 }
  const dx = values.length > 1 ? w / (values.length - 1) : 0
  const y = (v: number) => pad + (h - 2 * pad) * (1 - (v - lo) / (hi - lo))
  let d = '', pen = false
  values.forEach((v, i) => {
    if (v === null || !Number.isFinite(v)) { pen = false; return }
    d += `${pen ? 'L' : 'M'}${(i * dx).toFixed(1)} ${y(v).toFixed(1)}`
    pen = true
  })
  return d
}

export type Range = 'live' | '1h' | '24h' | '7d' | '30d'
export const RANGES: { id: Range, label: string, secs: number }[] = [
  { id: 'live', label: 'Live', secs: 900 },
  { id: '1h', label: '1h', secs: 3600 },
  { id: '24h', label: '24h', secs: 86400 },
  { id: '7d', label: '7d', secs: 7 * 86400 },
  { id: '30d', label: '30d', secs: 30 * 86400 },
]

/** The `[from, to]` of a range ending at `now` (epoch seconds). */
export function rangeBounds(r: Range, now: number): [number, number] {
  const secs = RANGES.find(x => x.id === r)?.secs ?? 900
  return [now - secs, now]
}

/** Whether live windows extend a chart of this range (10 s windows only make sense at fine tiers). */
export function appendsLive(r: Range): boolean {
  return r === 'live' || r === '1h'
}

/** The engine's fixed bucket bounds for seconds: 50 µs to about 80 s, 25% apart (diagnostics.py). */
export const LOG_BOUNDS = Array.from({ length: 64 }, (_, i) => 50e-6 * 1.25 ** i)

/** The error function (Abramowitz-Stegun 7.1.26, |error| < 1.5e-7). */
export function erf(x: number): number {
  const t = 1 / (1 + 0.3275911 * Math.abs(x))
  const y = 1 - ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x)
  return x >= 0 ? y : -y
}

/** Illustrative buckets around a typical value, for a histogram diagram without data. */
export function synthBuckets(example: number, unit: Unit, range?: [number, number] | null): Buckets {
  const log = unit === 's'
  const [lo, hi] = range ?? [Math.min(0, example * 2), Math.max(1, Math.abs(example) * 3)]
  const bounds = log ? LOG_BOUNDS : Array.from({ length: 41 }, (_, i) => lo + ((hi - lo) * i) / 40)
  const sigma = log ? 0.6 : Math.max(Math.abs(example) * 0.6, (hi - lo) / 20)
  const cdf = (x: number) => 0.5 * (1 + erf((log ? (x > 0 ? (Math.log(x) - Math.log(Math.max(example, 1e-6))) / sigma : -9) : (x - example) / sigma) / Math.SQRT2))
  let prev = 0
  const counts = bounds.map(b => { const p = cdf(b); const c = Math.round((p - prev) * 1000); prev = p; return c })
  counts.push(Math.round((1 - prev) * 1000))
  return { bounds, counts }
}

/** Seconds in a window binding such as `10 s`, `15 min` or `1 h`; null for anything else (e.g. `now`). */
export function windowSecs(w: string): number | null {
  const m = w.trim().match(/^(\d+(?:\.\d+)?)\s*(s|sec|min|m|h|d)$/)
  if (!m) return null
  const n = Number(m[1])
  return n * ({ s: 1, sec: 1, min: 60, m: 60, h: 3600, d: 86400 } as Record<string, number>)[m[2]]
}

/** What a diagram template is fed: the live value (or the example), the declaration and its bindings. */
export type DiagramInput = {
  value: number
  /** False when `value` is the declared example */
  live: boolean
  decl: Pick<MetricDecl, 'kind' | 'unit' | 'bands' | 'range'>
  bindings: Record<string, string>
  quantiles: { p50: number, p90: number, p99: number } | null
  buckets: Buckets | null
}

/** A chart's fixed x range when its data can't set one: with at most one x value uPlot picks a
 *  degenerate (multi-year) time scale, so the requested range is pinned instead. */
export function pinnedX(xs: number, from?: number, to?: number): [number, number] | null {
  if (xs > 1 || from === undefined || to === undefined || !(to > from)) return null
  return [from, to]
}

/** `≤ ` / `≥ ` for a linear histogram's quantile at or past its range edge (the under/over slot), else ''. */
export function edgeMark(v: number | null | undefined, range: [number, number] | null | undefined): string {
  if (v === null || v === undefined || !range) return ''
  return v <= range[0] ? '≤ ' : v >= range[1] ? '≥ ' : ''
}
