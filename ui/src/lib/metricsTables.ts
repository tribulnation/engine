// Cells, cards and rows of the Metrics page, built from the summary: aggregation across
// series, no-data reasons, small multiples and the Tasks and Venues tables.

import type { BandState, Bands, Flag, MetricDecl, MetricsSummary, SeriesSummary, SparkPoint } from './metrics'
import { bandOf, declLookup, filterSeries, headline } from './metricsData'
import type { DeclLookup, Filters } from './metricsData'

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

/** A short label for one series among its siblings: market coin, account, task id or process. */
export function seriesLabel(s: SeriesSummary, siblings: SeriesSummary[] = []): string {
  const base = placeLabel(s, siblings)
  return s.extra ? `${s.extra} · ${base}` : base
}

function placeLabel(s: SeriesSummary, siblings: SeriesSummary[] = []): string {
  // A collateral (`sim_a:sim_a:USDT`) or margin pool (`sim_a:perp`) reads by its last part, with the account when several.
  const coin = s.market ? s.market.split(':').pop() ?? s.market : null
  const multiAccount = new Set(siblings.map(x => x.account)).size > 1
  if (coin) return multiAccount && s.account ? `${s.account} ${coin}` : coin
  if (s.account) return s.account
  return s.task ? s.task.slice(s.task.indexOf('/') + 1) : s.host
}

/** A card: one metric, with small multiples when it has several series. */
export type Card = {
  key: string
  title: string
  origin: string
  decl: MetricDecl
  total: Cell
  multiples: { label: string, cell: Cell }[]
  /** The multiples are a breakdown by this extra label (`reason`), folded across tasks */
  breakdown?: string
  /** Set when this card could not be built; the rest of the page still renders */
  error?: string
}

function cardOf(decl: MetricDecl, series: SeriesSummary[], origin: string, title = decl.name): Card {
  try {
    return buildCard(decl, series, origin, title)
  } catch (e) {
    const total: Cell = { decl, value: null, band: null, spark: [], series, reason: null }
    return { key: `${origin}|${decl.name}`, title, origin, decl, total, multiples: [], error: e instanceof Error ? e.message : String(e) }
  }
}

function buildCard(decl: MetricDecl, series: SeriesSummary[], origin: string, title: string): Card {
  const total = cellOf(series, decl)
  if (decl.extra && series.length) {
    // A breakdown by the extra label (`reason`): one row per value, folded across tasks, largest first.
    const byExtra = group(series, s => s.extra ?? 'none')
    const multiples = [...byExtra.entries()].map(([label, ss]) => ({ label, cell: cellOf(ss, decl) }))
      .sort((a, b) => (b.cell.value ?? -1) - (a.cell.value ?? -1) || a.label.localeCompare(b.label))
    return { key: `${origin}|${decl.name}`, title, origin, decl, total, multiples, breakdown: decl.extra.name }
  }
  // One row per label (market, account, task): series that share one (several tasks calling one market) fold
  // into it, counters summed, the rest at their worst; the drawer still lists each series.
  const byLabel = group(series, s => seriesLabel(s, series))
  const multiples = byLabel.size > 1
    ? [...byLabel.entries()].map(([label, ss]) => ({ label, cell: cellOf(ss, decl) })).sort((a, b) => a.label.localeCompare(b.label))
    : []
  return { key: `${origin}|${decl.name}`, title, origin, decl, total, multiples }
}

/** The page model: engine cards, task rows, account rows, std and plug-in cards. */
export type Page = {
  engine: Card[]
  tasks: TaskRow[]
  accounts: AccountRow[]
  std: Card[]
  plugins: { process: string, cards: Card[] }[]
  /** Tasks and venues metrics no table column shows (and venue series without an account) */
  taskCards: Card[]
  venueCards: Card[]
  lookup: DeclLookup
}

export type TaskRow = { task: string, process: string, cells: Record<TaskCol, Cell>, band: BandState | null }
export type TaskCol = 'up' | 'restarts' | 'errors' | 'warnings' | 'log_errors' | 'loop' | 'handler' | 'inbox'
export const TASK_COLS: { id: TaskCol, label: string, metric: string }[] = [
  { id: 'up', label: 'up', metric: 'task.up' },
  { id: 'restarts', label: 'restarts', metric: 'task.restarts' },
  { id: 'errors', label: 'errors', metric: 'task.errors' },
  { id: 'warnings', label: 'log warn', metric: 'task.log_warnings' },
  { id: 'log_errors', label: 'log err', metric: 'task.log_errors' },
  { id: 'loop', label: 'loop p99', metric: 'task.loop_time' },
  { id: 'handler', label: 'handler p99', metric: 'task.handler_time' },
  { id: 'inbox', label: 'inbox', metric: 'task.inbox_depth' },
]

export type AccountRow = { account: string, cells: Record<AccountCol, Cell>, band: BandState | null }
export type AccountCol = 'placed' | 'cancels' | 'calls' | 'write_rtt' | 'rejected' | 'errors' | 'fill_lag' | 'feed_down' | 'margin'
/** Account table columns: placed/cancels/calls per minute, write rtt p99, rejected, errors; fill lag p90, feed down, worst margin.
 *  `venue.replaced` and `venue.read_rtt` are not columns: they get cards under the table. */
export const ACCOUNT_COLS: { id: AccountCol, label: string, metrics: string[], tip?: string }[] = [
  { id: 'placed', label: 'placed', metrics: ['venue.placed'] },
  { id: 'cancels', label: 'cancels', metrics: ['venue.cancelled'] },
  { id: 'calls', label: 'calls', metrics: ['venue.calls'] },
  { id: 'write_rtt', label: 'write p99', metrics: ['venue.write_rtt'] },
  { id: 'rejected', label: 'rejected', metrics: ['venue.rejected'] },
  { id: 'errors', label: 'errors', metrics: ['venue.errors', 'venue.rate_limited'] },
  { id: 'fill_lag', label: 'fill lag p90', metrics: ['fill.lag'] },
  { id: 'feed_down', label: 'feed down', metrics: ['fill_feed.down_s'] },
  { id: 'margin', label: 'mm / equity', metrics: ['collateral.margin_ratio'], tip: 'Maintenance margin over equity, worst margin pool or isolated market. The venue liquidates at 100 %; the bands are the RiskWatch warn and critical ratios (default 50 % and 75 %).' },
]
const IN_TABLE = new Set(ACCOUNT_COLS.flatMap(c => c.metrics))

function worst(cells: Cell[]): BandState | null {
  return cells.some(c => c.band === 'bad') ? 'bad' : cells.some(c => c.band === 'warn') ? 'warn' : cells.some(c => c.band) ? 'ok' : null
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

/** Build the page from the summary under the filters. */
export function buildPage(sum: MetricsSummary, f: Filters): Page {
  const lookup = declLookup(sum.defs)
  const series = filterSeries(sum.series, f)
  const byMetric = group(series, s => s.metric)
  const of = (id: string) => byMetric.get(id) ?? []
  const decl = (id: string) => lookup({ metric: id })?.decl ?? null
  const inGroup = (g: MetricDecl['group']) => sum.defs.filter(d => d.group === g)

  const engine = inGroup('engine').map(d => cardOf(d, of(d.id), 'engine'))

  const taskSeries = series.filter(s => lookup(s)?.decl.group === 'tasks')
  const tasks = [...group(taskSeries, s => s.task).entries()].map(([task, ss]) => {
    const cells = Object.fromEntries(TASK_COLS.map(c => [c.id, cellOf(ss.filter(s => s.metric === c.metric), decl(c.metric))])) as Record<TaskCol, Cell>
    return { task, process: task.split('/')[0], cells, band: worst(Object.values(cells)) }
  }).sort((a, b) => a.task.localeCompare(b.task))

  const venueSeries = series.filter(s => s.account && IN_TABLE.has(s.metric))
  const accounts = [...group(venueSeries, s => s.account).entries()].map(([account, ss]) => {
    const cells = Object.fromEntries(ACCOUNT_COLS.map(c => {
      const mine = ss.filter(s => c.metrics.includes(s.metric))
      const d = decl(c.metrics[0])
      const cell = cellOf(mine, d)
      // An account no feeder covers says so, not the metric's generic reason.
      const why = !mine.length ? d?.no_data_by_account?.[account] : undefined
      return [c.id, why ? { ...cell, reason: why } : cell]
    })) as Record<AccountCol, Cell>
    return { account, cells, band: worst(Object.values(cells)) }
  }).sort((a, b) => a.account.localeCompare(b.account))

  const std = inGroup('std').filter(d => !IN_TABLE.has(d.id)).map(d => cardOf(d, of(d.id), 'std'))

  // Built-ins are shown by default: what no column shows gets a card.
  const inTasks = new Set(TASK_COLS.map(c => c.metric))
  const taskCards = inGroup('tasks').filter(d => !inTasks.has(d.id)).map(d => cardOf(d, of(d.id), 'tasks'))
  const venueCards = inGroup('venues').flatMap(d => {
    if (!IN_TABLE.has(d.id)) return [cardOf(d, of(d.id), 'venues')]
    const loose = of(d.id).filter(s => !s.account)
    return loose.length ? [cardOf(d, loose, 'venues', `${d.name} · no account`)] : []
  })

  const owners = group(inGroup('plugin'), d => d.owner ?? d.id.split(':')[0])
  const plugins = [...owners.entries()].map(([process, ds]) => {
    const cards = ds.map(d => cardOf(d, of(d.id), process))
    addGapRow(cards, of)
    return { process, cards }
  }).sort((a, b) => a.process.localeCompare(b.process))

  return { engine, tasks, accounts, std, plugins, taskCards, venueCards, lookup }
}

/** Which of `series` a drawer opens on: the worst band, then the largest |value|. */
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

/** The headline stat of a cell's metric, for labels (`p99`, `rate`, …). */
export function cellStat(c: Cell): string {
  return c.decl ? headline(c.decl) : 'last'
}

export const GAP_LABEL = 'no guard'
export const GAP_TIP = 'Not live and no guard holding (replace and post-fill gaps): 1 − quoting − Σ paused, worst task'

/** A maker's `paused` card gets one computed row: the share of time with no order live and no guard
 *  holding (replace and post-fill gaps), 1 − quoting − Σ paused per task, the worst task shown. */
export function addGapRow(cards: Card[], of: (id: string) => SeriesSummary[]): void {
  const paused = cards.find(c => c.decl.name === 'paused' && c.decl.unit === 'bool' && c.breakdown)
  const quoting = cards.find(c => c.decl.name === 'quoting' && c.decl.unit === 'bool')
  if (!paused || !quoting || paused.error) return
  const q = of(quoting.decl.id).filter(s => s.task && s.value !== null)
  const held = of(paused.decl.id)
  const gaps = q.map(s => 1 - (s.value ?? 0) - held.filter(p => p.task === s.task).reduce((a, p) => a + (p.value ?? 0), 0))
  if (!gaps.length) return
  const value = Math.max(0, Math.min(1, Math.max(...gaps)))
  // No series of its own: the card's drawer stays on `paused` (quoting has its own card).
  paused.multiples.push({ label: GAP_LABEL, cell: { decl: paused.decl, value, band: null, spark: [], series: [], reason: null } })
}
