// The Metrics page, built from the summary: each metric as one line (its series folded into one figure), in the
// sections the page shows, what is out of band, and one metric with all its series.

import type { BandState, Bands, Flag, MetricDecl, MetricsSummary, SeriesSummary, SparkPoint } from './metrics'
import { bandOf, fmtStat, headline, metricName, scaleOf } from './metricsData'
import type { Scale } from './metricsData'

/** One value on the page: possibly several series folded into one. */
export type Cell = {
  decl: MetricDecl | null
  value: number | null
  band: BandState | null
  spark: SparkPoint[]
  series: SeriesSummary[]
  /** Set when there is nothing to show */
  reason: string | null
  /** The bands that apply: the series' resolved ones (per-instance thresholds), else the definition's */
  bands?: Bands | null
  /** `stale` when every live series is (value kept, greyed); `capped` when one dropped label sets */
  flag?: Flag | null
  /** The quote currency of a `quote` value; null when the series mix currencies (then no total) */
  quote?: string | null
  /** The value is a range edge: the quantile sits in the histogram's over/under slot */
  clip?: 'over' | 'under' | null
  /** Histograms: samples behind the value, and the seconds they span when wider than the last minute */
  n?: number
  window?: number
}

/** What a missing value says when the engine gave no reason. */
export const NOT_REPORTED = 'not reported yet'

/** How values of one metric fold: counters add up, the rest keep the worst (the largest |v| with abs bands). */
function folder(d: MetricDecl | null): (a: number, b: number) => number {
  if (!d || d.kind === 'counter') return (a, b) => a + b
  if (d.bands?.abs) return (a, b) => (Math.abs(b) > Math.abs(a) ? b : a)
  return d.bands?.worse === 'lower' ? (a, b) => Math.min(a, b) : (a, b) => Math.max(a, b)
}

/** Fold `series` (of one or more metrics) into one cell; `decl` decides how. */
export function cellOf(series: SeriesSummary[], decl: MetricDecl | null): Cell {
  // A stale gauge (not set for 3 × every) keeps its value, greyed; one quiet for 15 min has none.
  const live = series.filter(s => !(s.stale && s.value === null) && (s.value !== null || s.spark.some(p => p[1] !== null)))
  if (!live.length) {
    const reason = series.some(s => s.stale) ? 'no value for 15 minutes' : decl?.no_data ?? NOT_REPORTED
    return { decl, value: null, band: null, spark: [], series, reason }
  }
  const quotes = new Set(live.map(s => s.quote ?? ''))
  const quote = quotes.size === 1 ? [...quotes][0] || null : null
  const bands = live.find(s => s.bands)?.bands ?? decl?.bands ?? null
  const flag: Flag | null = live.every(s => s.flag === 'stale') ? 'stale' : live.some(s => s.flag === 'capped') ? 'capped' : null
  const stat = decl ? headline(decl) : null
  const clip = live.length === 1 && stat ? live[0].clip?.[stat as 'p50' | 'p90' | 'p99'] ?? null : null
  if (decl?.unit === 'quote' && quotes.size > 1) {
    // Never summed across quote currencies: each market shows its own.
    return { decl, value: null, band: worstBand(live.map(s => s.band)), spark: [], series: live, reason: 'several quote currencies: see each market', bands, flag, quote }
  }
  const f = folder(decl)
  const vals = live.map(s => s.value).filter((v): v is number => v !== null)
  const value = vals.length ? vals.reduce(f) : null
  const byTs = new Map<number, number | null>()
  for (const s of live) {
    for (const [ts, v] of s.spark) {
      const prev = byTs.get(ts)
      byTs.set(ts, v === null ? prev ?? null : prev === undefined || prev === null ? v : f(prev, v))
    }
  }
  const spark = [...byTs.entries()].sort((a, b) => a[0] - b[0]) as SparkPoint[]
  // Several series: the worst of their own server bands. One metric's thresholds
  // don't apply to a sum of several (errors + rejects), nor to a total across markets.
  const oneMetric = new Set(live.map(s => s.metric)).size === 1
  const band = live.length === 1
    ? live[0].band ?? bandOf(value, bands)
    : worstBand(live.map(s => s.band)) ?? (oneMetric ? bandOf(value, bands) : null)
  // A live series without a current value: a histogram with no sample in 15 minutes.
  const reason = value === null ? 'nothing in the last 15 min' : null
  // The 15 min note only when no folded series had a sample in the last minute.
  const hist = live.filter(s => s.window !== undefined)
  const window = hist.length ? Math.min(...hist.map(s => s.window ?? 0)) : undefined
  const n = hist.length ? hist.filter(s => s.window === window).reduce((a, s) => a + (s.n ?? 0), 0) : undefined
  return { decl, value, band, spark, series: live, reason, bands, flag, quote, clip, n, window }
}

function worstBand(bands: (BandState | null | undefined)[]): BandState | null {
  return bands.includes('bad') ? 'bad' : bands.includes('warn') ? 'warn' : bands.includes('ok') ? 'ok' : null
}

/**
 * The series a search keeps: those of the metrics `q` names (by the name on the page, the id or the owning process),
 * and those of the tasks, accounts, venues and markets it names. Without `defs` only the labels are searched.
 */
export function searchSeries(series: SeriesSummary[], q: string, defs: MetricDecl[] = []): SeriesSummary[] {
  const needle = q.trim().toLowerCase()
  if (!needle) return series
  const named = new Set(defs.filter(d => `${metricName(d)} ${d.id} ${d.owner ?? ''}`.toLowerCase().includes(needle)).map(d => d.id))
  return series.filter(s => named.has(s.metric) || [s.task, s.account, s.venue, s.market].some(l => l?.toLowerCase().includes(needle)))
}

function group<T>(xs: T[], key: (x: T) => string | null): Map<string, T[]> {
  const out = new Map<string, T[]>()
  for (const x of xs) {
    const k = key(x)
    if (k === null) continue
    if (!out.has(k)) out.set(k, [])
    out.get(k)!.push(x)
  }
  return out
}

/** One metric as a line of the page: its series folded into one figure (counters add up, the rest keep the worst). */
export type MetricRow = {
  decl: MetricDecl
  name: string
  /** The process that declares it, for a strategy's own metric */
  owner: string
  cell: Cell
  /** The figure and its unit; a breakdown (stacks by status) has no one figure, so neither */
  n: string
  unit: string
  /** The series the line opens: the worst, then the largest; null when it has none */
  lead: number | null
}

/** A part of the page: the engine's own metrics, those of every task, of the venues, and what each process measures itself. */
export type Section = {
  id: 'engine' | 'tasks' | 'venues' | 'processes'
  label: string
  rows: MetricRow[]
  /** Metrics with no figure now: behind one line, each with its reason (`cell.reason`) */
  quiet: MetricRow[]
}

const SECTIONS: { id: Section['id'], label: string, groups: MetricDecl['group'][] }[] = [
  { id: 'engine', label: 'Engine', groups: ['engine'] },
  { id: 'tasks', label: 'Tasks', groups: ['tasks'] },
  { id: 'venues', label: 'Venues', groups: ['venues', 'std'] },
  { id: 'processes', label: 'Processes', groups: ['plugin'] },
]

function rowOf(decl: MetricDecl, series: SeriesSummary[]): MetricRow {
  const cell = cellOf(series, decl)
  const p = fmtStat(cell.value, decl, undefined, cell.quote)
  const parts = decl.extra && cell.series.length > 1
  // A yes/no of several series is how many say yes: "12 of 13", not the "no" of the one that does not.
  const told = cell.series.filter(s => s.value !== null)
  const counted = decl.unit === 'bool' && headline(decl) !== 'mean' && told.length > 1
  return {
    decl, cell, name: metricName(decl), owner: decl.group === 'plugin' ? decl.owner ?? decl.id.split(':')[0] : '',
    n: parts || cell.value === null ? '' : counted ? String(told.filter(s => s.value! >= 0.5).length) : p.n,
    unit: parts || cell.value === null ? '' : counted ? `of ${told.length}` : p.u,
    lead: cell.series.length ? cell.series[leadIndex(cell.series)].id : null,
  }
}

/**
 * The page's sections. `q` keeps the metrics it names and the series of the tasks, accounts and markets it names
 * (`searchSeries`); a metric with neither is left out. A section with no figure at all is left out too, except the
 * engine's own when nothing is searched.
 */
export function sections(sum: MetricsSummary, q = ''): Section[] {
  const searching = q.trim() !== ''
  const byMetric = group(searchSeries(sum.series, q, sum.defs), s => s.metric)
  const named = new Set(searching ? searchSeries(sum.defs.map(d => ({ metric: d.id }) as SeriesSummary), q, sum.defs).map(s => s.metric) : [])
  return SECTIONS.map(({ id, label, groups }) => {
    const all = sum.defs.filter(d => groups.includes(d.group) && (!searching || named.has(d.id) || byMetric.has(d.id)))
      .map(d => rowOf(d, byMetric.get(d.id) ?? []))
      .sort((a, b) => a.owner.localeCompare(b.owner))
    const has = (r: MetricRow) => r.cell.value !== null || r.cell.series.length > 0
    return { id, label, rows: all.filter(has), quiet: all.filter(r => !has(r)) }
  }).filter(s => (s.id === 'engine' && !searching) || s.rows.length + (searching ? s.quiet.length : 0) > 0)
}

/** How long (s) a series that is back within its limits keeps its place among those out of band */
export const HOLD_SECS = 60
/** What was out of band lately: when each series was last bad, and last out of band at all (epoch s), as of `now` */
export type Held = { now: number, last: Map<number, { bad: number, out: number }> }
export const NOTHING_HELD: Held = { now: 0, last: new Map() }

/**
 * Notes which of `series` are out of band now. A value hovering at its limit changes band every few seconds; listed by the band
 * of the moment, its row would come, go and change place as often, and the page under it would jump. So a series
 * keeps its place for `HOLD_SECS` after it is back within its limits (see `heldBand`).
 */
export function holdBands(was: Held, series: SeriesSummary[], now: number): Held {
  const last: Held['last'] = new Map()
  for (const [id, e] of was.last) if (now - e.out < HOLD_SECS) last.set(id, e)
  for (const s of series) {
    if (s.band === 'bad' || s.band === 'warn') last.set(s.id, { bad: s.band === 'bad' ? now : last.get(s.id)?.bad ?? 0, out: now })
  }
  return { now, last }
}

/** The worst band a noted series had within the last `HOLD_SECS`. */
function notedBand(held: Held, id: number): 'bad' | 'warn' | null {
  const e = held.last.get(id)
  if (!e) return null
  return held.now - e.bad < HOLD_SECS ? 'bad' : held.now - e.out < HOLD_SECS ? 'warn' : null
}

/** The band a series is ordered by: its own while out of band, else the worst noted within the last `HOLD_SECS`. */
export function heldBand(held: Held, s: Pick<SeriesSummary, 'id' | 'band'>): 'bad' | 'warn' | null {
  const noted = notedBand(held, s.id)
  return s.band === 'bad' || noted === 'bad' ? 'bad' : s.band === 'warn' ? 'warn' : noted
}

/**
 * The summary with `task.up` as the rest of the dashboard reads a task: only of the tasks that are meant to run, which
 * are those that run and those that failed. One that was stopped by hand or with its stack, or that finished, is not
 * down, and one the engine no longer has is no task: neither is listed as not running.
 */
export function upOfMeant(sum: MetricsSummary, tasks: { key: string, status: string }[]): MetricsSummary {
  const meant = new Set(tasks.filter(t => t.status !== 'stopped').map(t => t.key))
  return { ...sum, series: sum.series.filter(s => s.metric !== 'task.up' || !s.task || meant.has(s.task)) }
}

/**
 * The series that say something a task's status does not, out of band: those of running tasks and of the engine
 * itself, as on the Overview. A task that failed or was stopped is out of every band at once; its series only
 * repeat that it is down, and `task.up` is its status under another name.
 */
export function telling(series: SeriesSummary[], running: Set<string>): SeriesSummary[] {
  return series.filter(s => s.metric !== 'task.up' && (!s.task || running.has(s.task)))
}

/**
 * The series to list as out of band, bad before warn: those `held` noted within the last minute. Note the
 * `telling` ones: then a series back within its limits, or of a task between two restarts, stays a minute.
 */
export function outOfBand(series: SeriesSummary[], held: Held): SeriesSummary[] {
  const rank = (s: SeriesSummary) => (notedBand(held, s.id) === 'bad' ? 0 : 1)
  return series.filter(s => notedBand(held, s.id)).sort((a, b) => rank(a) - rank(b))
}

/** One metric with all its series, for its own page: the open one, and the others to compare with. */
export type Detail = {
  decl: MetricDecl
  /** Every series of the metric, out of band first (`heldBand`), then by name: a row keeps its place while its value changes */
  series: SeriesSummary[]
  /** The open series: the one asked for, else the worst (then the largest); null when the metric has none */
  open: SeriesSummary | null
  /** One scale for the list, so the series compare */
  scale: Scale
}

/** The page of metric `id`, or null when no such metric is declared. */
export function metricDetail(sum: MetricsSummary, id: string, seriesId: number | null, held: Held = NOTHING_HELD): Detail | null {
  const decl = sum.defs.find(d => d.id === id)
  if (!decl) return null
  const mine = sum.series.filter(s => s.metric === id)
  const rank = (s: SeriesSummary) => ({ bad: 2, warn: 1, none: 0 })[heldBand(held, s) ?? 'none']
  const name = (s: SeriesSummary) => [s.task, s.account, s.market, s.extra, s.host].filter(Boolean).join(' ')
  const series = [...mine].sort((a, b) => rank(b) - rank(a) || name(a).localeCompare(name(b)))
  const open = mine.find(s => s.id === seriesId) ?? mine[leadIndex(mine)] ?? null
  const quotes = new Set(mine.map(s => s.quote).filter(Boolean))
  return { decl, series, open, scale: scaleOf(decl, mine.map(s => s.value), quotes.size === 1 ? [...quotes][0] : null) }
}

/** What a series is of, apart from its task: its labels as the engine has them, and its process when there are several. */
export function seriesWhere(s: Pick<SeriesSummary, 'account' | 'market' | 'extra' | 'host'>, hosts = 1): string {
  return [s.extra, s.account, s.market, hosts > 1 ? s.host : null].filter(Boolean).join(' · ')
}

/** Which of `series` a cell opens: the worst band, then the largest |value|. */
export function leadIndex(series: SeriesSummary[]): number {
  const rank = (s: SeriesSummary) => (s.band === 'bad' ? 2 : s.band === 'warn' ? 1 : 0)
  let best = 0
  series.forEach((s, i) => {
    const b = series[best]
    const size = (x: SeriesSummary) => (x.value === null ? -1 : Math.abs(x.value))
    if (rank(s) > rank(b) || (rank(s) === rank(b) && size(s) > size(b))) best = i
  })
  return best
}
