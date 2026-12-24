import { describe, expect, it } from 'vitest'
import type { MetricDecl, MetricsSummary, SeriesSummary } from './metrics'
import {
  HOLD_SECS, NOTHING_HELD, NOT_REPORTED, cellOf, heldBand, holdBands, leadIndex, metricDetail, outOfBand, searchSeries, sections, seriesWhere, telling, upOfMeant,
} from './metricsTables'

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

describe('sections', () => {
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

  it('gives each metric one line, in the part of the page it belongs to', () => {
    const parts = sections(sum)
    expect(parts.map(p => [p.id, p.rows.map(r => r.name)])).toEqual([
      ['engine', ['CPU']],
      ['tasks', ['Running', 'Restarts']],
      ['venues', ['Orders placed']],
      ['processes', ['Quote edge']],
    ])
  })

  it('folds the series of a metric into one figure with its unit, and opens the worst of them', () => {
    const [engine, tasks, venues, own] = sections(sum)
    expect([engine.rows[0].n, engine.rows[0].unit]).toEqual(['20', '%'])
    const restarts = tasks.rows[1]
    expect([restarts.n, restarts.unit, restarts.cell.band]).toEqual(['4', '/h', 'bad'])
    expect([venues.rows[0].n, venues.rows[0].unit]).toEqual(['45', '/min'])
    expect([own.rows[0].owner, own.rows[0].n, own.rows[0].unit]).toEqual(['market-maker', '3', 'bps'])
    expect(sum.series.find(s => s.id === own.rows[0].lead)?.task).toBe('market-maker/btc')
  })

  it('keeps what has no figure behind one line, with the reason', () => {
    const [engine, , venues] = sections(sum)
    expect(engine.quiet.map(r => [r.name, r.cell.reason, r.lead])).toEqual([['Worker call', 'single process', null]])
    expect(venues.quiet.map(r => [r.name, r.cell.reason])).toEqual([['Fills', NOT_REPORTED]])
  })

  it('leaves out a part nothing reports, never the engine\'s own', () => {
    const none = sections({ ...sum, series: [] })
    expect(none.map(p => [p.id, p.rows.length, p.quiet.length])).toEqual([['engine', 0, 2]])
  })

  it('narrows to what the search names: a task, an account or a market', () => {
    const parts = sections(sum, ' ETH ')
    // Only what matches: the engine's own figures name no task, so they leave with the rest.
    expect(parts.map(p => p.id)).toEqual(['venues', 'processes'])
    expect(parts[0].rows[0].n).toBe('15')
    expect(sum.series.find(s => s.id === parts[1].rows[0].lead)?.task).toBe('market-maker/eth')
    expect(searchSeries(sum.series, 'eth').map(s => s.metric)).toEqual(['venue.placed', 'market-maker:quote_edge'])
    expect(searchSeries(sum.series, 'sim_a').filter(s => s.account).length).toBe(2)
  })

  it('finds a metric by its name, with all its series', () => {
    const named = sum.defs.find(d => d.id === 'venue.placed')!
    const byId = sections(sum, 'venue.placed')
    expect(byId.map(p => p.id)).toEqual(['venues'])
    expect(byId[0].rows.map(r => r.decl.id)).toEqual(['venue.placed'])
    expect(byId[0].rows[0].cell.series.length).toBe(sum.series.filter(s => s.metric === 'venue.placed' && s.value !== null).length)
    // By the name the page shows, whatever the case.
    const word = sections(sum, byId[0].rows[0].name.toUpperCase())
    expect(word.flatMap(p => p.rows.map(r => r.decl.id))).toContain(named.id)
    expect(sections(sum, 'no such metric')).toEqual([])
  })

  it('counts a yes/no of several tasks instead of saying the "no" of one', () => {
    const up = decl({ id: 'task.up', group: 'tasks', unit: 'bool', bands: { on: 'last', warn: null, bad: 0.5, worse: 'lower' } })
    const of = (values: (number | null)[]) => sections({ now: 0, defs: [up], series: values.map((value, i) => series({ metric: 'task.up', task: `t/${i}`, value })) })[1].rows[0]
    expect([of([1, 0, 1, null]).n, of([1, 0, 1, null]).unit]).toEqual(['2', 'of 3'])
    expect([of([0]).n, of([0]).unit]).toEqual(['no', ''])
  })

  it('shows no figure and no unit for a breakdown', () => {
    const pauses = decl({ id: 'market-maker:pauses', name: 'pauses', group: 'plugin', owner: 'market-maker', kind: 'counter', extra: { name: 'reason', values: ['warmup', 'hedge_gate', 'other'] } })
    const [, own] = sections({
      now: 0, defs: [pauses], series: [
        series({ metric: pauses.id, task: 'market-maker/btc', extra: 'warmup', value: 0.01 }),
        series({ metric: pauses.id, task: 'market-maker/eth', extra: 'hedge_gate', value: 0.05 }),
      ],
    })
    expect([own.rows[0].n, own.rows[0].unit]).toEqual(['', ''])
  })

  it('lists as out of band the series of running tasks and of the engine, bad first', () => {
    const all = [
      series({ metric: 'task.restarts', task: 'maker/btc', band: 'warn' }),
      series({ metric: 'task.up', task: 'hedger/btc', band: 'bad' }),
      series({ metric: 'proc.cpu', band: 'bad' }),
      series({ metric: 'task.up', task: 'maker/btc', band: 'ok' }),
    ]
    all.push(series({ metric: 'task.up', task: 'maker/btc', band: 'bad' })) // between two restarts: its status says so
    const held = holdBands(NOTHING_HELD, telling(all, new Set(['maker/btc'])), 1000)
    expect(outOfBand(all, held).map(s => [s.metric, s.band])).toEqual([['proc.cpu', 'bad'], ['task.restarts', 'warn']])
    expect(heldBand(held, all[1])).toBe('bad') // a stopped task's series is not listed, but its figure still is out of band
  })

  it('keeps a series listed for a minute after it is back within its limits, bad before warn', () => {
    const a = series({ metric: 'task.restarts', task: 'maker/btc', band: 'warn' })
    const c = series({ metric: 'proc.cpu', band: 'bad' })
    let held = holdBands(NOTHING_HELD, [a, c], 1000)
    const calm = [{ ...a, band: 'ok' as const }, { ...c, band: 'warn' as const }]
    held = holdBands(held, calm, 1030)
    expect(heldBand(held, calm[0])).toBe('warn')
    expect(heldBand(held, calm[1])).toBe('bad') // the worst of the last minute
    expect(outOfBand(calm, held).map(s => s.metric)).toEqual(['proc.cpu', 'task.restarts'])
    // A task between two restarts is not running for a moment: its series is not noted then, and stays listed.
    held = holdBands(held, [calm[1]], 1040)
    expect(outOfBand(calm, held).map(s => s.metric)).toEqual(['proc.cpu', 'task.restarts'])
    held = holdBands(held, calm, 1000 + HOLD_SECS)
    expect(outOfBand(calm, held).map(s => [s.metric, heldBand(held, s)])).toEqual([['proc.cpu', 'warn']])
    expect(held.last.has(a.id)).toBe(false)
  })

  it('opens a metric on the series asked for, else its worst, and lists them in a steady order', () => {
    const d = metricDetail(sum, 'market-maker:quote_edge', null)!
    expect(d.series.map(s => s.task)).toEqual(['market-maker/btc', 'market-maker/eth'])
    expect(d.open?.task).toBe('market-maker/btc')
    expect(d.scale.unit).toBe('bps')
    const eth = d.series[1]
    expect(metricDetail(sum, 'market-maker:quote_edge', eth.id)!.open).toBe(eth)
    expect(metricDetail(sum, 'market-maker:quote_edge', -1)!.open?.task).toBe('market-maker/btc')
    expect(metricDetail(sum, 'worker.rpc', null)).toMatchObject({ series: [], open: null })
    expect(metricDetail(sum, 'no.such', null)).toBeNull()
    const flagged = { ...sum, series: sum.series.map(s => (s.task === 'market-maker/eth' ? { ...s, band: 'warn' as const } : s)) }
    expect(metricDetail(flagged, 'market-maker:quote_edge', null)!.series.map(s => s.task)).toEqual(['market-maker/eth', 'market-maker/btc'])
  })

  it('says where a series is measured', () => {
    expect(seriesWhere({ account: 'hl', market: 'hl:perp:BTC', extra: null, host: 'manager' })).toBe('hl · hl:perp:BTC')
    expect(seriesWhere({ account: null, market: null, extra: 'warmup', host: 'worker-1' }, 2)).toBe('warmup · worker-1')
    expect(seriesWhere({ account: null, market: null, extra: null, host: 'manager' })).toBe('')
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

  it('opens a metric on the worst series, then the largest value, never an empty one', () => {
    expect(leadIndex([series({ value: null }), series({ value: 0.4 }), series({ value: 0.2 })])).toBe(1)
    expect(leadIndex([series({ value: 0.9 }), series({ value: 0.1, band: 'warn' })])).toBe(1)
  })
})

describe('upOfMeant', () => {
  it('counts as not running only tasks meant to run: not one stopped on purpose, nor one the engine no longer has', () => {
    const up = (task: string, value: number) => series({ metric: 'task.up', task, value })
    const sum = {
      metrics: [], status: {},
      series: [up('watch/btc', 1), up('watch/eth', 0), up('dca/failed', 0), up('watch/gone', 0), series({ metric: 'task.restarts', task: 'watch/eth', value: 2 })],
    } as unknown as MetricsSummary
    const tasks = [{ key: 'watch/btc', status: 'running' }, { key: 'watch/eth', status: 'stopped' }, { key: 'dca/failed', status: 'failed' }]
    const out = upOfMeant(sum, tasks)
    expect(out.series.filter(s => s.metric === 'task.up').map(s => s.task)).toEqual(['watch/btc', 'dca/failed'])
    // Every other series of a stopped task stays.
    expect(out.series.filter(s => s.metric === 'task.restarts')).toHaveLength(1)
  })
})
