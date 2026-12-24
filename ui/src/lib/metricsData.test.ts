import { describe, expect, it } from 'vitest'
import type { HistoryPoint, MetricDecl, SeriesSummary, WindowRow } from './metrics'
import {
  appendWindows, bandOf, pinnedX, resolvedBands, thresholds, bucketBars, bucketQuantile, declLookup, diagramOf,
  fmtParts, fmtRate, fmtValue, headline, limitLead, limitsOf, metricHref, metricName, pointValue, rangeBounds, scaleOf, sparkPath, synthBuckets, ticksOf,
  windowSecs,
} from './metricsData'

const decl = (o: Partial<MetricDecl>): MetricDecl => ({
  id: 'x', name: 'x', kind: 'gauge', unit: 'count', labels: [], explain: null, bands: null, def_hash: 'h', group: 'engine', ...o,
})
const series = (o: Partial<SeriesSummary>): SeriesSummary => ({
  id: 1, metric: 'x', host: 'manager', task: null, account: null, venue: null, market: null,
  value: null, p99: null, band: null, spark: [], ...o,
})
const pt = (ts: number, n = 1, mean = 1): HistoryPoint => [ts, n, mean, mean, mean, mean, null, null, null]

describe('formatting', () => {
  it('scales seconds, bytes, quote amounts and ratios', () => {
    expect(fmtValue(0.0042, 's')).toBe('4.2 ms')
    expect(fmtValue(0.00004, 's')).toBe('40 µs')
    expect(fmtValue(1.5, 's')).toBe('1.5 s')
    expect(fmtValue(410 * 2 ** 20, 'bytes')).toBe('410 MB')
    expect(fmtParts(18200, 'quote', 'USDT')).toEqual({ n: '18.2k', u: 'USDT' })
    expect(fmtParts(-420, 'quote', 'USD').n).toBe('−420')
    expect(fmtValue(1200, 'quote', 'USDT')).toBe('1.2k USDT')
    expect(fmtValue(1200, 'quote')).toBe('1.2k')
    expect(fmtValue(0, 'quote', null)).toBe('0 quote?') // a series without its currency never looks unitless
    expect(fmtValue(0.23, 'ratio')).toBe('23 %')
    expect(fmtValue(1, 'bool')).toBe('yes')
    expect(fmtValue(0, 'bool')).toBe('no')
    expect(fmtValue(3.14, 'bps')).toBe('3.14 bps')
  })

  it('shows a missing value as a dash, never 0', () => {
    expect(fmtValue(null, 'count')).toBe('—')
    expect(fmtValue(NaN, 's')).toBe('—')
    expect(fmtRate(null).n).toBe('—')
  })

  it('picks the readable rate period', () => {
    expect(fmtRate(2.4)).toEqual({ n: '2.4', u: '/s' })
    expect(fmtRate(0.35)).toEqual({ n: '21', u: '/min' })
    expect(fmtRate(3 / 3600)).toEqual({ n: '3', u: '/h' })
    expect(fmtRate(0)).toEqual({ n: '0', u: '/min' })
    expect(fmtRate(0.35, 'count', 'h')).toEqual({ n: '1260', u: '/h' })
    expect(fmtRate(2, 'quote', undefined, 'USDT')).toEqual({ n: '2', u: 'USDT/s' })
  })
})

describe('headline and points', () => {
  it('leads with the banded stat, else by kind', () => {
    expect(headline(decl({ kind: 'counter' }))).toBe('rate')
    expect(headline(decl({ kind: 'gauge' }))).toBe('last')
    expect(headline(decl({ kind: 'gauge', unit: 'bool' }))).toBe('mean')
    expect(headline(decl({ kind: 'histogram', unit: 's' }))).toBe('p99')
    expect(headline(decl({ kind: 'histogram', bands: { on: 'p50', warn: 2, bad: 0, worse: 'lower' } }))).toBe('p50')
  })

  it('reads a rate per second from n × mean over the step', () => {
    const p: HistoryPoint = [0, 4, 2.5, 1, 4, 3, 0.1, 0.2, 0.3]
    expect(pointValue(p, 'rate', 10)).toBe(1)
    expect(pointValue(p, 'last', 10)).toBe(3)
    expect(pointValue(p, 'p99', 10)).toBe(0.3)
    expect(pointValue([0, 0, null, null, null, null, null, null, null], 'rate', 10)).toBeNull()
  })
})

describe('bands', () => {
  const higher = { on: 'p99', warn: 0.05, bad: 0.2, worse: 'higher' } as const
  const lower = { on: 'last', warn: 0.15, bad: 0.1, worse: 'lower' } as const
  it('classifies by direction, thresholds inclusive', () => {
    expect(bandOf(0.01, higher)).toBe('ok')
    expect(bandOf(0.05, higher)).toBe('warn')
    expect(bandOf(0.2, higher)).toBe('bad')
    expect(bandOf(0.31, lower)).toBe('ok')
    expect(bandOf(0.12, lower)).toBe('warn')
    expect(bandOf(0.1, lower)).toBe('bad')
  })
  it('has no band without bands, thresholds or value', () => {
    expect(bandOf(1, null)).toBeNull()
    expect(bandOf(null, higher)).toBeNull()
    expect(bandOf(1, { ...higher, warn: null, bad: null })).toBeNull()
  })
  it('compares |value| with abs bands', () => {
    const abs = { on: 'last', warn: 300, bad: 1000, worse: 'higher', abs: true } as const
    expect(bandOf(-1200, abs)).toBe('bad')
    expect(bandOf(-400, abs)).toBe('warn')
    expect(bandOf(-100, abs)).toBe('ok')
  })
})

describe('diagrams', () => {
  it('keeps a declared known template, drops an unknown one to text', () => {
    const d = { template: 'distance', bindings: { a: 'quote', b: 'hedge' } }
    expect(diagramOf(decl({ explain: { text: '', example: 1, diagram: d } }))).toBe(d)
    expect(diagramOf(decl({ explain: { text: '', example: 1, diagram: { template: 'spiral', bindings: {} } } }))).toBeNull()
  })
  it('defaults by kind: histogram, rate, banded gauge to level, else text', () => {
    expect(diagramOf(decl({ kind: 'histogram' }))?.template).toBe('histogram')
    expect(diagramOf(decl({ kind: 'counter' }))?.template).toBe('rate')
    expect(diagramOf(decl({ bands: { on: 'last', warn: 1, bad: 2, worse: 'higher' } }))?.template).toBe('level')
    expect(diagramOf(decl({}))).toBeNull()
  })
  it('parses window bindings', () => {
    expect(windowSecs('10 s')).toBe(10)
    expect(windowSecs('15 min')).toBe(900)
    expect(windowSecs('1 h')).toBe(3600)
    expect(windowSecs('now')).toBeNull()
  })
})

describe('lookup and filters', () => {
  it('finds definitions by id, plug-ins included', () => {
    const look = declLookup([decl({ id: 'task.up' }), decl({ id: 'market-maker:quote_edge', group: 'plugin' })])
    expect(look({ metric: 'market-maker:quote_edge' })?.plugin).toBe(true)
    expect(look({ metric: 'task.up' })?.plugin).toBe(false)
    expect(look({ metric: 'nope' })).toBeNull()
  })
  it('names a metric in words, and a strategy\'s own by its declared name', () => {
    expect(metricName(decl({ id: 'proc.loop_lag', name: 'loop_lag' }))).toBe('Event loop lag')
    expect(metricName(decl({ id: 'watch:spread', name: 'spread' }))).toBe('Spread')
    expect(metricName(decl({ id: 'maker:quote_edge', name: 'quote_edge' }))).toBe('Quote edge')
  })
  it('links to a metric and its series, keeping the span and the search it came from', () => {
    expect(metricHref('watch:spread')).toBe('/metrics?metric=watch%3Aspread')
    expect(metricHref('task.restarts', 7, { range: 'live', q: '' })).toBe('/metrics?metric=task.restarts&series=7')
    expect(metricHref('task.restarts', 7, { range: '24h', q: 'btc' })).toBe('/metrics?metric=task.restarts&series=7&range=24h&q=btc')
  })
  it('puts a column of values in one unit with one number of decimals', () => {
    const rtt = scaleOf(decl({ kind: 'histogram', unit: 's' }), [0.0159, 0.00593, null])
    expect([rtt.unit, rtt.n(0.0159), rtt.n(0.00593), rtt.n(null), rtt.n(0)]).toEqual(['ms', '15.9', '5.9', '–', '0'])
    const rate = scaleOf(decl({ kind: 'counter' }), [3 / 60, 0.2 / 60])
    expect([rate.unit, rate.n(3 / 60), rate.n(0.2 / 60)]).toEqual(['/min', '3.00', '0.20'])
    const whole = scaleOf(decl({ kind: 'counter' }), [3 / 60, 1 / 60, 0])
    expect([whole.n(3 / 60), whole.n(0)]).toEqual(['3', '0'])
    // A page that reads one rate in several places sets its period, whatever the column's largest value.
    const hourly = scaleOf(decl({ kind: 'counter' }), [0, 1 / 60], null, 'h')
    expect([hourly.unit, hourly.n(1 / 60)]).toEqual(['/h', '60'])
    const share = scaleOf(decl({ unit: 'ratio' }), [0.559, 0.2])
    expect([share.unit, share.n(0.559)]).toEqual(['%', '55.9'])
    expect(scaleOf(decl({ kind: 'histogram', unit: 's' }), [0.25, 0.000001]).n(0.000001)).toBe('<1') // too small for the column's unit, not "0"
    const held = scaleOf(decl({ unit: 'bool' }), [0.9, 0.425]) // a yes/no gauge reads as the share of time it held
    expect([held.unit, held.n(0.425)]).toEqual(['%', '42.5'])
  })
  it('gives an axis round ticks in the unit shown', () => {
    expect(ticksOf(0, 0.045, 1000)).toEqual([{ at: 0, label: '0' }, { at: 0.02, label: '20' }, { at: 0.04, label: '40' }])
    expect(ticksOf(0, 1.15, 1).map(t => t.label)).toEqual(['0.0', '0.5', '1.0'])
    expect(ticksOf(5, 5, 1)).toEqual([])
  })
  it('reads the limits of a band in the order they are crossed', () => {
    const up = { on: 'p99' as const, warn: 0.05, bad: 0.25, worse: 'higher' as const }
    expect(limitsOf(up)).toEqual([{ state: 'warn', at: 0.05 }, { state: 'bad', at: 0.25 }])
    expect(limitLead(up, 'warn')).toBe('warn from ')
    const down = { on: 'last' as const, warn: 0.15, bad: 0.1, worse: 'lower' as const }
    expect(limitLead(down, 'bad')).toBe('bad under ')
    expect(limitLead({ ...up, abs: true }, 'warn')).toBe('warn beyond ±')
    expect(limitsOf(null)).toEqual([])
  })
})

describe('live appends', () => {
  const rows: WindowRow[] = [
    { id: 7, closed: pt(20, 2), open: pt(30, 1), value: 1, p99: null, band: null },
    { id: 8, closed: pt(20, 9), open: null, value: 1, p99: null, band: null },
  ]
  it('replaces the window with the same ts, appends newer, drops before from', () => {
    const out = appendWindows([pt(0), pt(10), pt(20, 1)], rows, 7, 5)
    expect(out.map(p => [p[0], p[1]])).toEqual([[10, 1], [20, 2], [30, 1]])
  })
  it('skips open windows when asked (counters)', () => {
    expect(appendWindows([pt(10)], rows, 7, 0, true).map(p => p[0])).toEqual([10, 20])
  })
  it('leaves history alone for other series', () => {
    const pts = [pt(10)]
    expect(appendWindows(pts, rows, 99, 0)).toBe(pts)
  })
})

describe('buckets', () => {
  const b = { bounds: [1, 2, 3, 4], counts: [0, 5, 3, 2, 0] }
  it('takes quantiles as the upper bound of the rank bucket', () => {
    expect(bucketQuantile(b, 0.5)).toBe(2)
    expect(bucketQuantile(b, 0.8)).toBe(3)
    expect(bucketQuantile(b, 0.99)).toBe(4)
    expect(bucketQuantile({ bounds: [1], counts: [0, 0] }, 0.5)).toBeNull()
  })
  it('trims empty buckets at both ends', () => {
    expect(bucketBars(b)).toEqual([[1, 2, 5], [2, 3, 3], [3, 4, 2]])
  })
  it('synthesises buckets around an example', () => {
    const s = synthBuckets(0.024, 's')
    expect(s.counts.length).toBe(s.bounds.length + 1)
    const p50 = bucketQuantile(s, 0.5)!
    expect(p50).toBeGreaterThan(0.015)
    expect(p50).toBeLessThan(0.04)
    const lin = synthBuckets(3, 'bps', [-20, 40])
    expect(bucketQuantile(lin, 0.5)).toBeCloseTo(4.0, 0)
  })
})

describe('sparkPath and ranges', () => {
  it('breaks the line at gaps and draws nothing without values', () => {
    expect(sparkPath([1, 2, null, 3], 30, 10)).toMatch(/^M0\.0 .*L10\.0 .*M30\.0 /)
    expect(sparkPath([null, null], 30, 10)).toBeNull()
    expect(sparkPath([5], 30, 10)).toBe('M0.0 5.0')
  })
  it('ends ranges at now', () => {
    expect(rangeBounds('live', 1000)).toEqual([100, 1000])
    expect(rangeBounds('24h', 100000)).toEqual([13600, 100000])
  })
})

describe('bad-only bands and lone points', () => {
  it('bands with only a bad threshold (a fill_edge histogram)', () => {
    const b = { on: 'p50' as const, warn: null, bad: 2, worse: 'lower' as const, abs: false }
    expect(bandOf(1, b)).toBe('bad')
    expect(bandOf(3, b)).toBe('ok')
    const r = resolvedBands(b)!
    expect(r.noWarn).toBe(true)
    expect(thresholds(r)).toEqual([[2, 'bad']])
  })
  it('pins the requested x range for one point', () => {
    expect(pinnedX(1, 100, 1000)).toEqual([100, 1000])
    expect(pinnedX(0, 100, 1000)).toEqual([100, 1000])
    expect(pinnedX(2, 100, 1000)).toBeNull()
    expect(pinnedX(1)).toBeNull()
  })
})
