// Metrics wire types and requests. Every shape the manager
// sends for the Metrics page is declared here, so integration adjusts one file.

export type MetricKind = 'counter' | 'gauge' | 'histogram'
/** `quote`: an amount in the series' quote currency (`SeriesSummary.quote`), never summed across quotes */
export type Unit = 's' | 'bps' | 'quote' | 'ratio' | 'count' | 'bytes' | 'units' | 'bool'
export type Label = 'account' | 'venue' | 'market'
export type BandOn = 'last' | 'mean' | 'max' | 'rate' | 'p50' | 'p90' | 'p99'
export type BandState = 'ok' | 'warn' | 'bad'
export type Template = 'distance' | 'ratio' | 'latency' | 'histogram' | 'rate' | 'level'

/** `bands`: `on` is compared with `warn` and `bad`; `worse` says which way is bad; `abs` compares |value|.
 *  On a definition, `warn`/`bad` are null when each task resolves them from its params (the series carries them). */
export type Bands = {
  on: BandOn
  warn: number | null
  bad: number | null
  worse: 'higher' | 'lower'
  abs?: boolean
}

/** A series flag: `stale` (no data for 15 min, or a polled gauge not set for 3 × every), `capped` (label sets dropped). */
export type Flag = 'stale' | 'capped'
/** Quantiles that sit in the histogram's under/over slot: their value is the range edge. */
export type Clip = Partial<Record<'p50' | 'p90' | 'p99', 'over' | 'under'>>

/** An engine-owned diagram template and its caption bindings (each at most 40 chars). */
export type DiagramDecl = {
  template: string
  bindings: Record<string, string>
}

export type Explain = {
  /** The declaration's docstring */
  text: string | null
  formula?: string | null
  /** A typical value, drawn when there is no data */
  example: number | null
  diagram?: DiagramDecl | null
  /** True when `diagram` is the kind's default, not declared */
  diagram_default?: boolean
}

/** Page section of a definition: built-in groups, `std`, or a plug-in. */
export type Group = 'engine' | 'tasks' | 'venues' | 'std' | 'plugin'

/** One metric definition (`Metric.definition()` in metrics/decl.py). */
export type MetricDecl = {
  /** Stored name: `name` for built-in and std, `<process>:<name>` for a plug-in */
  id: string
  name: string
  /** The declaring process, for plug-ins */
  owner?: string | null
  kind: MetricKind
  unit: Unit
  scope?: 'task' | 'process'
  /** Declared label keys; the task is implicit */
  labels: Label[]
  explain: Explain | null
  bands: Bands | null
  /** The one extra label (`reason`) and its declared values */
  extra?: { name: string, values: string[] } | null
  /** Histogram range for units other than `s` (null when per instance: see the series) */
  range?: [number, number] | null
  /** Seconds between sets of a polled gauge (null when per instance) */
  every?: number | null
  /** Some of warn, bad, range or every come from each task's params */
  per_instance?: boolean
  /** std: the process class that feeds it */
  feeder?: string | null
  /** Histogram bucket upper bounds */
  bounds?: number[] | null
  def_hash: string
  group: Group
  /** Why the metric has no series at all, when it has none */
  no_data?: string | null
  /** Its process is no longer loaded: history only */
  unloaded?: boolean
  /** Declared (plug-in) or fed (std) by a class a local demo patch marks: badge it */
  prototype?: boolean
  /** std with an account label: why an account has no series ("not covered by an orders task") */
  no_data_by_account?: Record<string, string> | null
  /** std `book.age`: why a market has no series */
  no_data_by_market?: Record<string, string> | null
}

/** `[ts, v]`; `v` is null for a window with no data. */
export type SparkPoint = [number, number | null]

/** One series: a metric at one (host or process, task, account, venue, market) label set. */
export type SeriesSummary = {
  id: number
  /** The definition's `id` */
  metric: string
  /** The OS process that emitted it: `manager`, `w1`, … */
  host: string
  /** The process name of its task (`market-maker`), or null for host scope */
  process?: string | null
  /** Task key (`maker/btc`), or null for process scope */
  task: string | null
  account: string | null
  venue: string | null
  market: string | null
  /** The extra label's value (`warmup`), or null */
  extra?: string | null
  /** This series' resolved histogram range */
  range?: [number, number] | null
  /** The definition's bands with this series' resolved warn and bad */
  bands?: Bands | null
  every?: number | null
  /** Gauges: wall time of the last real set */
  set_at?: number | null
  /** Unit `quote`: the quote currency (`USDT`) */
  quote?: string | null
  flag?: Flag | null
  clip?: Clip | null
  kind?: MetricKind
  /** The banded statistic (`stat`) over the last minute; counters as a rate per second */
  value: number | null
  stat?: BandOn
  p99: number | null
  /** Histograms: samples behind `value`, and the seconds they span (60, or 900 when the last minute had none) */
  n?: number
  window?: number
  band: BandState | null
  /** No value for 15 minutes: the value is null */
  stale?: boolean
  /** The last 15 minutes, one point per 10 s window */
  spark: SparkPoint[]
}

/** `GET /api/metrics` */
export type MetricsSummary = {
  /** Server time, epoch seconds */
  now: number
  /** Live window length, seconds */
  step?: number | null
  state?: 'ok' | 'disabled' | 'unavailable' | 'failed'
  /** OS processes with recent series: `manager`, `w0`, … */
  hosts?: string[]
  defs: MetricDecl[]
  series: SeriesSummary[]
}

/** `[ts, n, mean, min, max, last, p50, p90, p99]`; quantiles are null except for histograms. */
export type HistoryPoint = [number, number, number | null, number | null, number | null, number | null, number | null, number | null, number | null]

/** Merged buckets: `counts[i]` holds values ≤ `bounds[i]` (above the previous bound); the last slot is over. */
export type Buckets = {
  bounds: number[]
  counts: number[]
}

/** One series in a history answer; histograms carry their dense bucket counts over the range. */
export type HistorySeries = Pick<SeriesSummary, 'id' | 'host' | 'task' | 'account' | 'venue' | 'market' | 'extra' | 'range' | 'bands' | 'quote' | 'kind'> & {
  points: HistoryPoint[]
  buckets?: number[] | null
  /** This series' own bucket bounds (its def_hash); the answer's `bounds` are the current def's */
  bounds?: number[] | null
}

/** `GET /api/metrics/history` */
export type MetricHistoryWire = {
  metric: string
  kind?: MetricKind | null
  from: number
  to: number
  /** Window length of the chosen tier, seconds */
  tier: number | null
  bounds?: number[] | null
  series: HistorySeries[]
}

/** The history of one series, as the page uses it. */
export type MetricHistory = {
  metric: string
  step: number
  from: number
  to: number
  points: HistoryPoint[]
  buckets: Buckets | null
}

/** One series on the live feed: its open and last closed window, and its summary now. */
export type WindowRow = {
  id: number
  open: HistoryPoint | null
  closed: HistoryPoint | null
  value: number | null
  stat?: BandOn
  p99: number | null
  band: BandState | null
  stale?: boolean
  flag?: Flag | null
  clip?: Clip | null
}

/** `WS /api/metrics/ws`, every 2 s. */
export type MetricsMessage =
  | { t: 'metrics', now: number, step?: number, windows: WindowRow[] }
  | { t: 'ping' }

/** Which series a history request is for. */
export type SeriesKey = Pick<SeriesSummary, 'metric' | 'host' | 'task' | 'account' | 'venue' | 'market' | 'extra'> & { id?: number }

const BASE = (import.meta.env.PUBLIC_MANAGER_URL ?? '').replace(/\/$/, '') + '/api'

async function getJson<T>(path: string): Promise<T> {
  const r = await fetch(`${BASE}${path}`)
  if (!r.ok) throw new Error(`${r.status} ${r.statusText}`)
  return r.json() as Promise<T>
}

/** Definitions and every series with its last value, band and sparkline. */
export function fetchMetrics(): Promise<MetricsSummary> {
  return getJson('/metrics')
}

/** Series counts by band and staleness: what the nav badge needs, without the series themselves. */
export type MetricsBadge = {
  state?: 'ok' | 'disabled' | 'unavailable' | 'failed'
  series: number
  bad: number
  warn: number
  stale: number
}

export function fetchMetricsBadge(): Promise<MetricsBadge> {
  return getJson('/metrics/badge')
}

/** One series' history from a history answer: the first matching series, buckets with their bounds. */
export function historyOf(w: MetricHistoryWire, id?: number): MetricHistory {
  const s = (id === undefined ? undefined : w.series.find(x => x.id === id)) ?? w.series[0]
  const bounds = s?.bounds ?? w.bounds ?? null
  return {
    metric: w.metric, step: w.tier ?? 10, from: w.from, to: w.to, points: s?.points ?? [],
    buckets: s?.buckets && bounds ? { bounds, counts: s.buckets } : null,
  }
}

/** The history of one series between `from` and `to` (epoch seconds). */
export async function fetchHistory(s: SeriesKey, from: number, to: number): Promise<MetricHistory> {
  // 1500 points: 24 h still reads at the 1 min tier (the server's default of 600 would pick 1 h).
  const q = new URLSearchParams({ metric: s.metric, host: s.host, from: String(from), to: String(to), points: '1500' })
  for (const k of ['task', 'account', 'venue', 'market'] as const) if (s[k]) q.set(k, s[k] as string)
  // The series id pins the exact series: null labels would otherwise match every series of the metric.
  if (s.id !== undefined) q.set('id', String(s.id))
  return historyOf(await getJson<MetricHistoryWire>(`/metrics/history?${q}`), s.id)
}

/** The live feed's URL, by the main feed's rules (`ws.ts`). */
export function metricsWsUrl(): string {
  if (import.meta.env.PUBLIC_WS_URL) return (import.meta.env.PUBLIC_WS_URL as string).replace(/\/api\/ws$/, '/api/metrics/ws')
  const base = (import.meta.env.PUBLIC_MANAGER_URL ?? '').replace(/\/$/, '')
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  return base ? base.replace(/^https?/, proto) + '/api/metrics/ws' : `${proto}://${location.host}/api/metrics/ws`
}
