import { describe, expect, it } from 'vitest'
import type { MetricDecl, MetricsSummary, SeriesSummary } from './metrics'
import { NO_FILTERS } from './metricsData'
import { GAP_LABEL, NOT_REPORTED, buildPage, cellOf, leadIndex, seriesLabel } from './metricsTables'

const decl = (o: Partial<MetricDecl>): MetricDecl => ({
  id: 'x', kind: 'gauge', unit: 'count', labels: [], explain: null, bands: null, def_hash: 'h', group: 'engine', ...o, name: o.name ?? o.id ?? 'x',
})
let ids = 0
const series = (o: Partial<SeriesSummary>): SeriesSummary => ({
  id: ++ids, metric: 'x', host: 'manager', task: null, account: null, venue: null, market: null,
  value: null, p99: null, band: null, spark: [], ...o,
})

describe('cellOf', () => {
  const counter = decl({ id: 'venue.placed', kind: 'counter' })
  const rtt = decl({ id: 'venue.order_rtt', kind: 'histogram', unit: 's', bands: { on: 'p99', warn: 0.25, bad: 0.6, worse: 'higher' } })
  const liq = decl({ id: 'account.liq_distance', unit: 'ratio', bands: { on: 'last', warn: 0.15, bad: 0.1, worse: 'lower' } })

  it('adds counters, keeps the worst of the rest, and bands the result', () => {
    expect(cellOf([series({ value: 1, spark: [[0, 1]] }), series({ value: 2, spark: [[0, 2]] })], counter).value).toBe(3)
    const c = cellOf([series({ value: 0.1 }), series({ value: 0.3 })], rtt)
    expect([c.value, c.band]).toEqual([0.3, 'warn'])
    expect(cellOf([series({ value: 0.31 }), series({ value: 0.12 })], liq).value).toBe(0.12)
  })

  it('bands a cell of several series by their own server bands, not one metric\'s thresholds', () => {
    const errors = decl({ id: 'venue.errors', kind: 'counter', bands: { on: 'rate', warn: 0.01, bad: 0.1, worse: 'higher' } })
    const c = cellOf([
      series({ metric: 'venue.errors', value: 0.02, band: 'warn' }),
      series({ metric: 'venue.rate_limited', value: 0.2, band: null }),
    ], errors)
    expect([c.value, c.band]).toEqual([0.22, 'warn'])
  })

  it('folds sparklines point by point', () => {
    const c = cellOf([series({ value: 1, spark: [[0, 1], [10, 2]] }), series({ value: 1, spark: [[0, 3], [10, null]] })], counter)
    expect(c.spark).toEqual([[0, 4], [10, 2]])
  })

  it('says why there is no data instead of showing 0', () => {
    expect(cellOf([], decl({ no_data: 'single process' }))).toMatchObject({ value: null, reason: 'single process' })
    expect(cellOf([], decl({})).reason).toBe(NOT_REPORTED)
    expect(cellOf([series({ value: null, stale: true, spark: [[0, 5]] })], decl({})).reason).toBe('no value for 15 minutes')
  })

  it('shows a counter at 0 once its series exists', () => {
    expect(cellOf([series({ value: 0, spark: [[0, 0]] })], counter)).toMatchObject({ value: 0, reason: null })
  })
})

describe('seriesLabel', () => {
  it('uses the market coin, adding the account when siblings span accounts', () => {
    const a = series({ market: 'sim_a:perp:BTC', account: 'sim_a' })
    const b = series({ market: 'sim_b:perp:BTC', account: 'sim_b' })
    expect(seriesLabel(a, [a])).toBe('BTC')
    expect(seriesLabel(a, [a, b])).toBe('sim_a BTC')
    expect(seriesLabel(series({ task: 'maker/eth' }))).toBe('eth')
  })
})

describe('buildPage', () => {
  const sum: MetricsSummary = {
    now: 0,
    defs: [
      decl({ id: 'proc.cpu', group: 'engine', unit: 'ratio' }),
      decl({ id: 'worker.rpc', group: 'engine', kind: 'histogram', no_data: 'single process' }),
      decl({ id: 'task.up', group: 'tasks', unit: 'bool' }),
      decl({ id: 'task.restarts', group: 'tasks', kind: 'counter', bands: { on: 'rate', warn: 1 / 3600, bad: 3 / 3600, worse: 'higher' } }),
      decl({ id: 'venue.placed', group: 'venues', kind: 'counter', labels: ['account', 'venue', 'market'] }),
      decl({ id: 'fills', group: 'std', kind: 'counter', labels: ['account', 'market'] }),
      decl({ id: 'market-maker:quote_edge', name: 'quote_edge', owner: 'market-maker', group: 'plugin', kind: 'histogram', unit: 'bps' }),
    ],
    series: [
      series({ metric: 'proc.cpu', value: 0.2, spark: [[0, 0.2]] }),
      series({ metric: 'task.up', task: 'maker/btc', value: 1 }),
      series({ metric: 'task.restarts', task: 'maker/btc', value: 4 / 3600, band: 'bad' }),
      series({ metric: 'task.up', task: 'hedger/btc', value: 0 }),
      series({ metric: 'venue.placed', task: 'maker/btc', account: 'sim_a', market: 'sim_a:perp:BTC', value: 0.5 }),
      series({ metric: 'venue.placed', task: 'maker/eth', account: 'sim_a', market: 'sim_a:perp:ETH', value: 0.25 }),
      series({ metric: 'market-maker:quote_edge', task: 'market-maker/btc', market: 'sim_a:perp:BTC', value: 3 }),
      series({ metric: 'market-maker:quote_edge', task: 'market-maker/eth', market: 'sim_a:perp:ETH', value: 2 }),
    ],
  }

  it('builds engine cards with no-data reasons', () => {
    const page = buildPage(sum, NO_FILTERS)
    expect(page.engine.map(c => c.title)).toEqual(['proc.cpu', 'worker.rpc'])
    expect(page.engine[1].total).toMatchObject({ value: null, reason: 'single process' })
  })

  it('builds one row per task, banded by its worst cell', () => {
    const page = buildPage(sum, NO_FILTERS)
    expect(page.tasks.map(t => [t.task, t.band])).toEqual([['hedger/btc', null], ['maker/btc', 'bad']])
    expect(page.tasks[0].cells.restarts.reason).toBe(NOT_REPORTED)
  })

  it('sums venue counters per account and leaves missing std columns as no data', () => {
    const page = buildPage(sum, NO_FILTERS)
    expect(page.accounts).toHaveLength(1)
    expect(page.accounts[0].cells.placed.value).toBe(0.75)
    expect(page.accounts[0].cells.fill_lag.value).toBeNull()
  })

  it('groups plug-ins by process with small multiples per market', () => {
    const page = buildPage(sum, NO_FILTERS)
    expect(page.plugins.map(p => p.process)).toEqual(['market-maker'])
    expect(page.plugins[0].cards[0].multiples.map(m => m.label)).toEqual(['BTC', 'ETH'])
    expect(page.std.map(c => c.title)).toEqual(['fills'])
  })

  it('applies filters', () => {
    const page = buildPage(sum, { ...NO_FILTERS, task: 'maker/eth' })
    expect(page.tasks).toHaveLength(0)
    expect(page.accounts[0].cells.placed.value).toBe(0.25)
  })

  it('breaks a metric with an extra label down by its value, folded across tasks', () => {
    const pauses = decl({ id: 'market-maker:pauses', name: 'pauses', group: 'plugin', owner: 'market-maker', kind: 'counter', extra: { name: 'reason', values: ['warmup', 'hedge_gate', 'other'] } })
    const page = buildPage({
      now: 0, defs: [pauses], series: [
        series({ metric: pauses.id, task: 'market-maker/btc', extra: 'warmup', value: 0.01 }),
        series({ metric: pauses.id, task: 'market-maker/eth', extra: 'warmup', value: 0.02 }),
        series({ metric: pauses.id, task: 'market-maker/eth', extra: 'hedge_gate', value: 0.05 }),
      ],
    }, NO_FILTERS)
    const card = page.plugins[0].cards[0]
    expect(card.breakdown).toBe('reason')
    expect(card.multiples.map(m => [m.label, m.cell.value])).toEqual([['hedge_gate', 0.05], ['warmup', 0.03]])
  })

  it('never sums quote amounts across currencies, and keeps a stale gauge greyed', () => {
    const notional = decl({ id: 'fill.notional', kind: 'counter', unit: 'quote', group: 'std' })
    const mixed = cellOf([series({ quote: 'USDT', value: 1 }), series({ quote: 'USD', value: 2 })], notional)
    expect(mixed.value).toBeNull()
    expect(mixed.reason).toMatch(/quote currencies/)
    expect(cellOf([series({ quote: 'USDT', value: 1 }), series({ quote: 'USDT', value: 2 })], notional)).toMatchObject({ value: 3, quote: 'USDT' })
    const age = decl({ id: 'book.age', unit: 's' })
    expect(cellOf([series({ value: 40, stale: true, flag: 'stale' })], age)).toMatchObject({ value: 40, flag: 'stale' })
  })

  it('opens a drawer on the worst series, then the largest value, never an empty one', () => {
    expect(leadIndex([series({ value: null }), series({ value: 0.4 }), series({ value: 0.2 })])).toBe(1)
    expect(leadIndex([series({ value: 0.9 }), series({ value: 0.1, band: 'warn' })])).toBe(1)
  })

  it('isolates a card that fails to build', () => {
    const bad = { ...sum, series: [...sum.series, { ...series({ metric: 'proc.cpu' }), spark: null as never }] }
    const page = buildPage(bad, NO_FILTERS)
    expect(page.engine[0].error).toBeTruthy()
    expect(page.engine[1].error).toBeUndefined()
  })
})

describe('plug-in pauses and coverage reasons', () => {
  it('adds a "not live, no guard" row to the paused card', () => {
    const q = decl({ id: 'mm:quoting', name: 'quoting', unit: 'bool', group: 'plugin', owner: 'mm' })
    const p = decl({ id: 'mm:paused', name: 'paused', unit: 'bool', group: 'plugin', owner: 'mm', extra: { name: 'reason', values: ['warmup', 'other'] } })
    const sum: MetricsSummary = {
      now: 0, defs: [q, p], series: [
        series({ metric: 'mm:quoting', task: 'mm/a', value: 0.4, spark: [[0, 0.4]] }),
        series({ metric: 'mm:paused', task: 'mm/a', extra: 'warmup', value: 0.1, spark: [[0, 0.1]] }),
      ],
    }
    const card = buildPage(sum, NO_FILTERS).plugins[0].cards.find(c => c.decl.name === 'paused')!
    const gap = card.multiples.find(m => m.label === GAP_LABEL)!
    expect(gap.cell.value).toBeCloseTo(0.5)
  })

  it('an account no feeder covers says so', () => {
    const lag = decl({ id: 'fill.lag', kind: 'histogram', unit: 's', group: 'std', feeder: 'Orders', no_data: 'x', no_data_by_account: { b: 'not covered by Orders' } })
    const placed = decl({ id: 'venue.placed', kind: 'counter', group: 'venues' })
    const sum: MetricsSummary = { now: 0, defs: [lag, placed], series: [series({ metric: 'venue.placed', account: 'b', value: 1, spark: [[0, 1]] })] }
    const row = buildPage(sum, NO_FILTERS).accounts[0]
    expect(row.cells.fill_lag.reason).toBe('not covered by Orders')
  })
})
