// The Metrics page's state and feed: the summary from `GET /api/metrics`, kept current by
// `/api/metrics/ws` while the page is open. While it is closed, only the nav badge's counts
// (`GET /api/metrics/badge`) are polled, every 30 s.

import { derived, get, writable } from 'svelte/store'
import { fetchHistory, fetchMetrics, fetchMetricsBadge, metricsWsUrl } from './metrics'
import type { MetricHistory, MetricsBadge, MetricsMessage, MetricsSummary, SeriesKey, SeriesSummary, WindowRow } from './metrics'
import { NO_FILTERS, declLookup, headline, pointValue } from './metricsData'
import type { Filters, Range } from './metricsData'

export const metricsSummary = writable<MetricsSummary | null>(null)
/** Why the summary could not be loaded (e.g. a manager without metrics) */
export const metricsError = writable<string | null>(null)
/** The last live frame, for open charts to append */
export const liveWindows = writable<{ now: number, rows: WindowRow[] } | null>(null)
export const metricsRange = writable<Range>('live')
export const metricsFilters = writable<Filters>({ ...NO_FILTERS })
/** The open drawer: a metric and the series it shows (small multiples), one selected */
export const openMetric = writable<{ metric: string, series: SeriesSummary[], index: number } | null>(null)

/** The polled badge counts while the page is closed; null while the summary is live. */
export const metricsBadge = writable<MetricsBadge | null>(null)

const countBad = (s: MetricsSummary | null) => s?.series.filter(x => x.band === 'bad').length ?? 0

/** Series in the bad band, for the nav badge: from the polled counts, else the summary. */
export const metricsBad = derived([metricsSummary, metricsBadge], ([s, b]) => b ? b.bad : countBad(s))

/** Where summary, badge and history come from: the manager, or the `?mock=1` fixture (no badge: counted from its summary). */
export type MetricsSource = {
  summary(): Promise<MetricsSummary>
  badge?(): Promise<MetricsBadge>
  history(s: SeriesKey, from: number, to: number): Promise<MetricHistory>
}
let source: MetricsSource = { summary: fetchMetrics, badge: fetchMetricsBadge, history: fetchHistory }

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

export async function loadBadge(): Promise<void> {
  try {
    if (source.badge) {
      metricsBadge.set(await source.badge())
    } else {
      const s = await source.summary()
      metricsBadge.set({ state: s.state, series: s.series.length, bad: countBad(s), warn: 0, stale: 0 })
    }
  } catch {
    // The badge keeps its last count; the page reports errors when opened.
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
 * refetch when an unknown series shows up); otherwise only the badge counts are polled, every 30 s.
 */
export function createMetricsFeed() {
  let ws: WebSocket | null = null
  let timer: ReturnType<typeof setTimeout> | null = null
  let poll: ReturnType<typeof setInterval> | null = null
  let live = false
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
    if (on) {
      metricsBadge.set(null)
      loadSummary()
      connect()
    } else {
      loadBadge()
      poll = setInterval(loadBadge, 30000)
    }
  }

  setLive(false)

  return {
    setLive,
    destroy() {
      destroyed = true
      close()
      if (poll) clearInterval(poll)
    },
  }
}
