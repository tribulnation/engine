// The metrics every page reads: the summary from `GET /api/metrics`, kept current by `/api/metrics/ws` while the
// Metrics page is open. While it is closed the summary is read again every 30 s, which is enough for what the other
// pages say from it (a task that logs errors, a figure out of its band).

import { derived, get, writable } from 'svelte/store'
import { fetchHistory, fetchMetrics, metricsWsUrl } from './metrics'
import type { MetricHistory, MetricsMessage, MetricsSummary, SeriesKey, SeriesSummary, WindowRow } from './metrics'
import { declLookup, headline, pointValue } from './metricsData'
import type { Range } from './metricsData'
import { tasks } from './live'
import { NOTHING_HELD, holdBands, telling } from './metricsTables'
import type { Held } from './metricsTables'

export const metricsSummary = writable<MetricsSummary | null>(null)
/** Why the summary could not be loaded (e.g. a manager without metrics) */
export const metricsError = writable<string | null>(null)
/** The last live frame, for open charts to append */
export const liveWindows = writable<{ now: number, rows: WindowRow[] } | null>(null)
export const metricsRange = writable<Range>('live')
let held: Held = NOTHING_HELD
/** What is out of band, of running tasks and the engine, or was within the last minute: its row keeps its place (`holdBands`) */
export const metricsHeld = derived([metricsSummary, tasks], ([sum, ts]) => {
  const running = new Set(ts.filter(t => t.status === 'running').map(t => t.key))
  if (sum) held = holdBands(held, telling(sum.series, running), Date.now() / 1000)
  return held
})
/** The tables shown whole ("Show all 240 tasks"), by their label: kept while the app is open, so Back finds them as left */
export const unfolded = writable<string[]>([])

/** Where summary and history come from: the manager, or the `?mock=1` fixture. */
export type MetricsSource = {
  summary(): Promise<MetricsSummary>
  history(s: SeriesKey, from: number, to: number): Promise<MetricHistory>
}
let source: MetricsSource = { summary: fetchMetrics, history: fetchHistory }

export function setMetricsSource(s: MetricsSource) {
  source = s
}

export function loadHistory(s: SeriesKey, from: number, to: number): Promise<MetricHistory> {
  return source.history(s, from, to)
}

export async function loadSummary(): Promise<void> {
  try {
    metricsSummary.set(await source.summary())
    metricsError.set(null)
  } catch (e) {
    metricsError.set(e instanceof Error ? e.message : String(e))
  }
}

const SPARK_SECS = 900

/** Fold one live frame into the summary (value, band, sparkline); series missing from it go stale. True if a series is unknown. */
export function applyWindows(now: number, rows: WindowRow[], step = 10): boolean {
  const sum = get(metricsSummary)
  liveWindows.set({ now, rows })
  if (!sum) return false
  const lookup = declLookup(sum.defs)
  const byId = new Map(sum.series.map(s => [s.id, s]))
  let unknown = false
  const changed = new Map<number, SeriesSummary>()
  for (const r of rows) {
    const s = byId.get(r.id)
    const d = s && lookup(s)?.decl
    if (!s || !d) { unknown = true; continue }
    let spark = s.spark
    if (r.closed) {
      const v = pointValue(r.closed, r.stat ?? headline(d), step)
      spark = s.spark.filter(p => p[0] !== r.closed![0] && p[0] > now - SPARK_SECS)
      spark.push([r.closed[0], v])
      spark.sort((a, b) => a[0] - b[0])
    }
    changed.set(r.id, { ...s, spark, value: r.value, p99: r.p99, band: r.band, stale: r.stale, stat: r.stat ?? s.stat, flag: r.flag ?? null, clip: r.clip ?? null })
  }
  // A frame carries every series seen in the last 15 min: one missing went quiet.
  for (const s of sum.series) {
    if (!changed.has(s.id) && !(s.stale && s.value === null && s.band === null)) {
      changed.set(s.id, { ...s, value: null, p99: null, band: null, stale: true, flag: 'stale', clip: null })
    }
  }
  if (changed.size) metricsSummary.set({ ...sum, now, series: sum.series.map(s => changed.get(s.id) ?? s) })
  return unknown
}

/**
 * Keep the summary current until `destroy()`. With `live`, the websocket feeds it (with a
 * refetch when an unknown series shows up); otherwise it is read again every 30 s.
 */
export function createMetricsFeed(startLive = false) {
  let ws: WebSocket | null = null
  let timer: ReturnType<typeof setTimeout> | null = null
  let poll: ReturnType<typeof setInterval> | null = null
  let live: boolean | null = null
  let destroyed = false
  let attempt = 0
  let refetchAt = 0

  function close() {
    if (ws) { ws.onclose = null; ws.close(); ws = null }
    if (timer) { clearTimeout(timer); timer = null }
  }

  function connect() {
    if (destroyed || !live) return
    try {
      ws = new WebSocket(metricsWsUrl())
    } catch {
      retry()
      return
    }
    ws.onopen = () => { attempt = 0 }
    ws.onmessage = e => {
      let m: MetricsMessage
      try { m = JSON.parse(e.data as string) as MetricsMessage } catch { return }
      if (m.t !== 'metrics') return
      if (applyWindows(m.now, m.windows, m.step ?? 10) && Date.now() > refetchAt) {
        refetchAt = Date.now() + 5000
        loadSummary()
      }
    }
    ws.onclose = () => { ws = null; retry() }
  }

  function retry() {
    if (destroyed || !live) return
    attempt++
    timer = setTimeout(connect, Math.min(1000 * 2 ** (attempt - 1), 15000))
  }

  function setLive(on: boolean) {
    if (on === live) return
    live = on
    if (poll) { clearInterval(poll); poll = null }
    close()
    void loadSummary()
    if (on) connect()
    else poll = setInterval(loadSummary, 30000)
  }

  setLive(startLive)

  return {
    setLive,
    destroy() {
      destroyed = true
      close()
      if (poll) clearInterval(poll)
    },
  }
}
