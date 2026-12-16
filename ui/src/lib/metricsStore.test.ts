import { describe, expect, it } from 'vitest'
import { get } from 'svelte/store'
import type { MetricsSummary } from './metrics'
import { applyWindows, loadBadge, metricsBad, metricsBadge, metricsSummary, setMetricsSource } from './metricsStore'

const summary = (): MetricsSummary => ({
  now: 100,
  defs: [{ id: 'proc.cpu', name: 'proc.cpu', kind: 'gauge', unit: 'ratio', labels: [], explain: null, def_hash: 'h', group: 'engine', bands: { on: 'last', warn: 0.8, bad: 0.95, worse: 'higher' } }],
  series: [{ id: 1, metric: 'proc.cpu', host: 'manager', task: null, account: null, venue: null, market: null, value: 0.2, p99: null, band: 'ok', spark: [[80, 0.2]] }],
})

describe('applyWindows', () => {
  it('updates value, band and sparkline from a frame', () => {
    metricsSummary.set(summary())
    const unknown = applyWindows(110, [{ id: 1, closed: [90, 5, 0.97, 0.9, 0.99, 0.97, null, null, null], open: null, value: 0.97, p99: null, band: 'bad' }])
    expect(unknown).toBe(false)
    const s = get(metricsSummary)!.series[0]
    expect([s.value, s.band]).toEqual([0.97, 'bad'])
    expect(s.spark).toEqual([[80, 0.2], [90, 0.97]])
    expect(get(metricsBad)).toBe(1)
  })
  it('reports unknown series so the page refetches', () => {
    metricsSummary.set(summary())
    expect(applyWindows(110, [{ id: 42, closed: null, open: null, value: 1, p99: null, band: null }])).toBe(true)
  })
  it('turns a series missing from the frame stale, so a quiet bad one stops lighting the badge', () => {
    metricsSummary.set({ ...summary(), series: [{ ...summary().series[0], value: 0.99, band: 'bad' }] })
    applyWindows(110, [])
    expect(get(metricsSummary)!.series[0]).toMatchObject({ value: null, band: null, stale: true })
    expect(get(metricsBad)).toBe(0)
  })
})

describe('nav badge', () => {
  it('uses the polled counts while the page is closed, else the summary', async () => {
    metricsSummary.set(summary())
    setMetricsSource({ summary: async () => summary(), badge: async () => ({ series: 3, bad: 2, warn: 1, stale: 0 }), history: async () => { throw new Error('unused') } })
    await loadBadge()
    expect(get(metricsBad)).toBe(2)
    metricsBadge.set(null)
    expect(get(metricsBad)).toBe(0)
  })
})
