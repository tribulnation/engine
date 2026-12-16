// Fixture of `?mock=1` (dev server only): synthetic processes (`ui/fixture/procs.py`) plus the
// built-in `spread-watch`, and tasks on three simulator accounts, with live-looking States,
// so the Graph page works without a manager. `DECLS` is their process graph,
// `graph.fixture.json`; regenerate it from `ui/` when the processes change:
//   tn engine graph -c fixture/engine.toml -o src/lib/graph.fixture.json

import type { Process, ProcessDecl, ProcessGraph, SchemaProperty, StateValue, Task, TaskStatus } from './types'
import graph from './graph.fixture.json'
import { MARKET_SPEC_FORMAT } from './markets'
import { feedStatus, graphTab, health, mergeStates, mock, processes, setTasks, view } from './stores'

/** A registered process as the manager lists it, from its declaration. */
function processOf(declaration: ProcessDecl): Process {
  return {
    name: declaration.name,
    description: declaration.doc,
    schema: {
      type: 'object',
      $defs: { MarketSpec: { type: 'object', format: MARKET_SPEC_FORMAT } },
      properties: Object.fromEntries(declaration.params.map(p => [
        p.name, { title: p.name, description: p.doc ?? undefined, ...p.schema } as SchemaProperty,
      ])),
      required: declaration.params.filter(p => p.required).map(p => p.name),
    },
    restart: declaration.restart,
    class_name: declaration.type,
    module: declaration.target.split(':')[0],
    requirements: declaration.requires.map(r => ({ name: r.name, process: r.process, all: r.all })),
    states: declaration.states.map(s => ({ name: s.name, ui: s.ui, derived: !!s.derived })),
    streams: declaration.streams.map(s => s.name),
    rpcs: declaration.rpcs.map(r => r.name),
    declaration,
  }
}

const STARTED = new Date(Date.now() - 754_000).toISOString()

/** A live task; `targets` as `[requirement, key]` pairs. */
function task(key: string, params: Record<string, unknown>, targets: [string, string][] = [], status: TaskStatus = 'running', attempt = 1): Task {
  const [process, id] = [key.slice(0, key.indexOf('/')), key.slice(key.indexOf('/') + 1)]
  return {
    process, id, key, status, params, attempt, start: 1,
    stop_reason: null, error: null, traceback: null,
    started_at: STARTED, stopped_at: null,
    targets: targets.map(([requirement, k]) => ({ requirement, id: k.slice(k.indexOf('/') + 1), key: k })),
  }
}

const ACCOUNTS = ['sim_a', 'sim_b', 'sim_c']
const MARKETS = ACCOUNTS.map(a => `${a}:perp:BTC`)
const spec = (market: string) => ({ market, multiplier: '1' })

/** Tasks on three simulator accounts; `venue-status/sim_c` left out, so the allocator's target shows as missing. */
export const fixtureTasks: Task[] = [
  task('venue-status/sim_a', { market: MARKETS[0] }),
  task('venue-status/sim_b', { market: MARKETS[1] }),
  ...ACCOUNTS.map(a => task(`account/${a}`, { account: a })),
  ...MARKETS.map((m, i) => task(`orders/${m}`, { market: spec(m), max_long: '1', max_short: '1' }, [['account', `account/${ACCOUNTS[i]}`]])),
  ...MARKETS.map((m, i) => task(`depth-listener/${m}`, { market: m }, [], i === 2 ? 'starting' : 'running', i === 2 ? 2 : 1)),
  task('allocator/btc', { markets: MARKETS.map(spec) }, [
    ...MARKETS.map((m): [string, string] => ['books', `depth-listener/${m}`]),
    ...MARKETS.map((m): [string, string] => ['orders', `orders/${m}`]),
    ...ACCOUNTS.map((a): [string, string] => ['venues', `venue-status/${a}`]),
    ...ACCOUNTS.map((a): [string, string] => ['accounts', `account/${a}`]),
  ]),
  task('market-maker/btc-a', { market: spec(MARKETS[0]), allocator: 'btc', spread_bps: '10', qty: '0.08' },
    [['orders', `orders/${MARKETS[0]}`], ['allocator', 'allocator/btc']]),
  task('grid/btc', { allocator: 'btc', levels: ['59000', '59500', '60500', '61000'], interval: 1 }, [['allocator', 'allocator/btc']]),
  task('twap/btc-b', { market: spec(MARKETS[1]), allocator: 'btc', qty: '0.05', duration: 'PT1H' },
    [['orders', `orders/${MARKETS[1]}`], ['allocator', 'allocator/btc']], 'waiting'),
  task(`spread-watch/${MARKETS[2]}`, { market: MARKETS[2] }),
]

const r2 = (x: number) => x.toFixed(4)

/** Plausible dashboard States of every fixture task at time `t` (seconds). */
function statesAt(t: number): Record<string, Record<string, unknown>> {
  const wave = (i: number, scale: number) => Math.sin(t / 7 + i) * scale
  const position = MARKETS.map((_, i) => Math.round(wave(i * 2, 0.6) * 100) / 100)
  const out: Record<string, Record<string, unknown>> = {
    'venue-status/sim_a': { live: true, updated: new Date().toISOString(), latency: Number((0.012 + Math.abs(wave(0, 0.01))).toFixed(4)) },
    'venue-status/sim_b': { live: true, updated: new Date().toISOString(), latency: Number((0.031 + Math.abs(wave(1, 0.02))).toFixed(4)) },
    'allocator/btc': {
      ready: true,
      capacity: Object.fromEntries(MARKETS.map((m, i) => [m, { buy: r2(1 - position[i]), sell: r2(1 + position[i]) }])),
      allotments: { 'market-maker/btc-a': { buy: r2(0.08), sell: r2(0.08) } },
      routes: Math.floor(t / 4),
      pending: t % 20 < 2 ? '0.0120' : '0',
    },
    'market-maker/btc-a': { unhedged: t % 9 < 1 ? '0.0042' : '0' },
    'grid/btc': { net: r2(position.reduce((a, p) => a + p, 0)), filled: Math.floor(t / 15) },
    [`spread-watch/${MARKETS[2]}`]: { spread: (2 + Math.abs(wave(5, 1.5))).toFixed(1), spread_bps: (0.33 + Math.abs(wave(5, 0.25))).toFixed(2) },
  }
  ACCOUNTS.forEach((a, i) => {
    out[`account/${a}`] = {
      balances: { [`${a}:perp`]: (100000 + wave(i, 800)).toFixed(2) },
      held: { [`${a}:perp`]: (1200 + wave(i + 1, 300)).toFixed(2) },
      free: { [`${a}:perp`]: (98800 + wave(i + 2, 900)).toFixed(2) },
    }
  })
  MARKETS.forEach((m, i) => {
    out[`orders/${m}`] = {
      ready: true,
      position: r2(position[i]),
      orders: i === 0 ? [
        { owner: 'market-maker/btc-a', side: 'buy', price: (60000 + wave(3, 40) - 12).toFixed(1), qty: '0.0800', client_id: '0x1f3a', id: '88412', status: 'live' },
        { owner: 'market-maker/btc-a', side: 'sell', price: (60000 + wave(3, 40) + 12).toFixed(1), qty: '0.0800', client_id: '0x1f3b', id: '88413', status: 'live' },
      ] : [],
      inflight: { buy: '0', sell: '0' },
      room: { buy: r2(1 - position[i]), sell: r2(1 + position[i]) },
    }
    if (i < 2) out[`depth-listener/${m}`] = { live: true }
  })
  return out
}

/** Show the fixture instead of a manager: fill the stores, then tick the States every second. */
export function startMock(): { destroy(): void } {
  const procs = DECLS.map(processOf)
  mock.set(true)
  processes.set(procs)
  setTasks(fixtureTasks, [])
  health.set({ status: 'ok', processes: procs.map(p => p.name), tasks: fixtureTasks.length, sim: true })
  feedStatus.set('connected')
  view.set('graph')
  graphTab.set('instances')
  const t0 = Date.now()
  const publish = () => {
    const updated_at = new Date().toISOString()
    for (const [key, values] of Object.entries(statesAt((Date.now() - t0) / 1000))) {
      const t = fixtureTasks.find(x => x.key === key)
      const states: Record<string, StateValue> = Object.fromEntries(Object.entries(values).map(([name, value]) => [name, { value, updated_at, truncated: false }]))
      if (t) mergeStates(key, t.start, t.attempt, states)
    }
  }
  publish()
  const timer = setInterval(publish, 1000)
  return { destroy: () => clearInterval(timer) }
}

/** Graph nodes of the fixture's processes (docs: reference/cli.md#the-graph-json), from `tn engine graph`. */
const DECLS = (graph as unknown as ProcessGraph).processes
