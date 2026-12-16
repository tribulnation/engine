// Fixture of the Sim panel for `?mock=1` (dev server only), next to the Graph page's: the
// venue of `engine.sim.toml` (BTC on sim_a, sim_b and sim_c), with resting quotes, one
// disagreeing belief and one failing check. It ticks every second, and answers the panel's
// `/api/sim` calls itself, so every control can be tried without a manager.

import { get } from 'svelte/store'
import { liveTasks, upsertTask } from './stores'
import { handleSimMessage } from './sim'
import type {
  AccountData, AssetData, BeliefData, BeliefOrder, BookConfigData, CheckData, ChecksData, ControlKind, EventData,
  FaultData, FaultReq, LevelData, MarketData, OrderData, Side, SimSnapshot, SimStateData,
} from './sim'
import { FAULT_DEFAULTS } from './sim'

const ACCOUNTS = ['sim_a', 'sim_b', 'sim_c']
const MARKETS = ACCOUNTS.map(a => `${a}:perp:BTC`)
/** Seconds the sim has run when the page loads, as the Graph fixture's tasks. */
const OFFSET = 754
const SOURCE = 'engine/engine.sim.toml'
const METHODS = [
  'cancel_open_orders', 'cancel_orders', 'collateral', 'delta', 'depth', 'depth_stream', 'fees', 'hold', 'index',
  'leverage', 'next_funding', 'open_orders', 'perp_collateral', 'perp_position', 'place_order', 'place_orders',
  'position', 'query_order', 'replace_orders', 'rules', 'trades_stream',
]

type SimMarket = {
  id: string
  account: string
  book: BookConfigData
  position: number
  entry: number
  orders: OrderData[]
}

/** The mock venue: everything the panel shows, mutable. */
type World = {
  t0: number
  paused: boolean
  mid: number
  volatility: string
  markets: SimMarket[]
  faults: FaultData[]
  faultIds: number
  events: EventData[]
  since: number
  first_failed: Partial<Record<string, number>>
  orderIds: number
  tradeIds: number
}

const BOOK: BookConfigData = {
  half_spread: '0.0001', level_step: '0.0001', level_qty: '0.5', levels: 20, basis: '0', basis_noise: '0.00005', touch_fill: '0.3',
}

let w: World

function at(): number {
  return (Date.now() - w.t0) / 1000 + OFFSET
}

const round = (x: number, step: number) => Math.round(x / step) * step
const px = (x: number) => round(x, 0.1).toFixed(1)
const qty = (x: number) => x.toFixed(4)

/** An event as recorded, before the log stamps it. */
type Unstamped<E> = E extends EventData ? Omit<E, 'seq' | 'at' | 'ts'> : never

function record(e: Unstamped<EventData>) {
  w.events.push({ ...e, seq: w.events.length, at: at(), ts: new Date().toISOString() } as EventData)
}

function control(action: ControlKind, target: string | null, detail: string) {
  record({ type: 'control', action, target, detail, actor: 'ui' })
}

function marketMid(m: SimMarket): number {
  return w.mid * (1 + Number(m.book.basis))
}

/** The crowd's levels of one side, best first, merged with our resting orders. */
function levels(m: SimMarket, side: Side): LevelData[] {
  const mid = marketMid(m)
  const half = Number(m.book.half_spread), step = Number(m.book.level_step), size = Number(m.book.level_qty)
  const byPrice = new Map<string, number>()
  for (let i = 0; i < Math.min(m.book.levels, 8); i++) {
    const p = px(mid * (1 - side * (half + i * step)))
    byPrice.set(p, (byPrice.get(p) ?? 0) + size * (0.6 + ((i * 7 + 3) % 9) / 10))
  }
  for (const o of m.orders.filter(o => o.side === side)) byPrice.set(o.price, (byPrice.get(o.price) ?? 0) + Number(o.remaining))
  return [...byPrice.entries()]
    .sort(([a], [b]) => side * (Number(b) - Number(a)))
    .slice(0, 5)
    .map(([price, q]) => ({ price, qty: qty(q) }))
}

function fill(m: SimMarket, o: OrderData, amount: number, maker: boolean) {
  const next = Math.round((m.position + o.side * amount) * 1e4) / 1e4
  const reduces = Math.sign(next) === Math.sign(m.position) && Math.abs(next) < Math.abs(m.position)
  // Not average entry: the last opening price is enough for a fixture.
  m.entry = next === 0 ? 0 : reduces ? m.entry : Number(o.price)
  m.position = next
  o.remaining = qty(Number(o.remaining) - amount)
  record({
    type: 'fill', trade_id: String(++w.tradeIds), account: m.account, market: m.id, order_id: o.id, client_id: o.client_id,
    side: o.side, qty: qty(amount), price: o.price, maker, fee: (amount * Number(o.price) * (maker ? 0.0002 : 0.0005)).toFixed(4),
    counterparty: null, position: qty(m.position),
  })
}

/** An IOC on `m` that fills at once: the hedge of a maker fill. */
function hedge(m: SimMarket, side: Side, amount: number) {
  const best = levels(m, side === 1 ? -1 : 1)[0]
  const o: OrderData = { id: String(++w.orderIds), client_id: `0x${w.orderIds.toString(16)}`, side, price: best.price, qty: qty(amount), remaining: qty(amount), order_type: 'LIMIT' }
  record({ type: 'placed', account: m.account, market: m.id, order_id: o.id, client_id: o.client_id, side, price: o.price, qty: o.qty, order_type: 'LIMIT', ioc: true })
  fill(m, o, amount, false)
}

/** Fill our resting orders the crowd's book has moved through, and hedge them. */
function cross() {
  for (const m of w.markets) {
    const mid = marketMid(m), half = Number(m.book.half_spread)
    for (const o of [...m.orders]) {
      const through = o.side === 1 ? Number(o.price) >= mid * (1 + half) : Number(o.price) <= mid * (1 - half)
      if (through) {
        const amount = Number(o.remaining)
        fill(m, o, amount, true)
        m.orders = m.orders.filter(x => x !== o)
        hedge(w.markets[1], o.side === 1 ? -1 : 1, amount)
      }
    }
  }
}

/** The Maker's quotes on sim_a: cancel the old pair, place one 12 ticks either side of the mid. */
function requote() {
  const m = w.markets[0]
  for (const o of m.orders) record({ type: 'cancelled', account: m.account, market: m.id, order_id: o.id, client_id: o.client_id, remaining: o.remaining })
  const mid = marketMid(m)
  m.orders = ([1, -1] as Side[]).map(side => {
    const id = String(++w.orderIds)
    const o: OrderData = { id, client_id: `0x${w.orderIds.toString(16)}`, side, price: px(mid - side * 12), qty: '0.1000', remaining: '0.1000', order_type: 'POST_ONLY' }
    record({ type: 'placed', account: m.account, market: m.id, order_id: id, client_id: o.client_id, side, price: o.price, qty: o.qty, order_type: 'POST_ONLY', ioc: false })
    return o
  })
}

function marketData(m: SimMarket): MarketData {
  return {
    id: m.id, account: m.account, symbol: 'BTC', asset: 'BTC', tick_size: '0.1', step_size: '0.001',
    book: m.book, mid: px(marketMid(m)), bids: levels(m, 1), asks: levels(m, -1),
    position: qty(m.position), entry: m.entry ? px(m.entry) : '0', orders: m.orders,
  }
}

function assetData(): AssetData {
  return { id: 'BTC', mid: px(w.mid), volatility: w.volatility, script_left: 0, markets: MARKETS }
}

function accountData(m: SimMarket, i: number): AccountData {
  const margin = Math.abs(m.position) * w.mid / 10
  const equity = 100000 + (m.entry ? (w.mid - m.entry) * m.position : 0) - i * 3.2
  return {
    id: m.account, venue_id: 'hyperliquid_testnet', quote: 'USDC', latency: [0.02, 0.05, 0.03][i],
    equity: equity.toFixed(2), free: (equity - margin).toFixed(2), margin: margin.toFixed(2), markets: [m.id],
  }
}

function beliefOrders(m: SimMarket): BeliefOrder[] {
  return m.orders.map(o => ({ id: o.id, client_id: o.client_id, owner: 'maker/btc-a', side: o.side, price: o.price, qty: o.remaining, status: 'live' }))
}

/** sim_a's Orders tracks the venue; sim_b's has an order in flight; sim_c's position is stale. */
function beliefs(): BeliefData[] {
  const [a, b, c] = w.markets
  const now = at()
  return [
    {
      market: a.id, task: `orders/${a.id}`, ready: true, position: qty(a.position), orders: beliefOrders(a),
      position_agrees: true, orders_agree: true, missing: [], unknown: [], disagreeing_for: null,
    },
    {
      market: b.id, task: `orders/${b.id}`, ready: true, position: qty(b.position),
      orders: [{ id: null, client_id: '0xbeef', owner: 'router/btc', side: 1, price: px(marketMid(b) + 20), qty: '0.0100', status: 'reserved' }],
      position_agrees: true, orders_agree: true, missing: [], unknown: [], disagreeing_for: null,
    },
    {
      market: c.id, task: `orders/${c.id}`, ready: true, position: qty(c.position + 0.05), orders: [],
      position_agrees: false, orders_agree: true, missing: [], unknown: [], disagreeing_for: now - (OFFSET - 41),
    },
  ]
}

function state(): SimStateData {
  return {
    at: at(),
    crowd: { paused: w.paused },
    assets: [assetData()],
    markets: w.markets.map(marketData),
    accounts: w.markets.map(accountData),
    faults: w.faults.map(f => ({ ...f, live: f.fault.duration === null || at() < f.added_at + f.fault.start + f.fault.duration })),
    beliefs: beliefs(),
  }
}

function check(name: CheckData['name'], label: string, detail: string, violations: string[], off = false): CheckData {
  const status = off ? 'off' : violations.length ? 'fail' : 'pass'
  if (status === 'fail' && w.first_failed[name] === undefined) w.first_failed[name] = at()
  return {
    name, label, detail, status, violations: violations.slice(-50), count: violations.length,
    first_failed_at: w.first_failed[name] ?? null, checked_at: at(),
  }
}

function checks(): ChecksData {
  const after = w.events.filter(e => e.at >= w.since)
  const selfTrades = after.flatMap(e => e.type === 'self_trade' ? [`${e.market}: ${e.qty} @ ${e.price} (#${e.taker_order} on #${e.maker_order}) at t+${e.at.toFixed(2)}s`] : [])
  const net = w.markets.reduce((s, m) => s + m.position, 0)
  const sinceStale = Math.max(w.since, OFFSET - 41)
  const stale = `orders/${MARKETS[2]}: position ${qty(w.markets[2].position + 0.05)}, venue ${qty(w.markets[2].position)} for ${(at() - sinceStale).toFixed(1)} s from t+${sinceStale.toFixed(2)}s`
  return {
    since: w.since,
    config: {
      groups: { btc: { markets: Object.fromEntries(MARKETS.map(m => [m, '1'])), target: '0', tolerance: '0.001' } },
      limits: Object.fromEntries(MARKETS.map(m => [m, ['1', '1']])),
      settle_within: 6,
      track_within: 3,
      interval: 1,
    },
    checks: [
      check('no_self_trades', 'No self-trades', 'every IOC against the book minus our own orders', selfTrades),
      check('no_rule_violations', 'No rule violations', 'tick, step, minimum size and value of every order', []),
      check('within_limits', 'Positions within limits', '3 markets, 1 long / 1 short each', w.markets.filter(m => Math.abs(m.position) > 1).map(m => `${m.id}: ${qty(m.position)}`)),
      check('exposure_settles', 'Net exposure settles within 6 s', `btc: 3 markets, target 0 ± 0.001; net now ${qty(net)}`, []),
      check('no_overshoot', 'No hedge overshoot', 'btc: no hedge leaves net further from target than before', []),
      check('beliefs_track', 'Beliefs track the venue within 3 s', '3 believers: orders on every market', at() - sinceStale > 3 ? [stale] : []),
    ],
  }
}

function snapshot(): SimSnapshot {
  return {
    t: 'sim_snapshot',
    info: {
      source: SOURCE, seed: 7, tick: 0.1, started_at: new Date(w.t0 - OFFSET * 1000).toISOString(),
      fault_kinds: ['latency', 'ambiguous', 'reject', 'rate_limit', 'partial', 'stall', 'drop', 'trades_lag', 'read_lag', 'outage'],
      methods: METHODS,
    },
    state: state(),
    checks: checks(),
    events: w.events.slice(-500),
    last_seq: w.events.length - 1,
  }
}

/** Push what changed since `seq` to the stores. */
function publish(seq: number) {
  handleSimMessage({ t: 'sim_state', state: state() })
  handleSimMessage({ t: 'sim_events', events: w.events.slice(seq), skipped: 0 })
}

function tick(n: number) {
  const seq = w.events.length
  if (!w.paused) {
    w.mid *= Math.exp((Math.sin(n * 1.7) + Math.cos(n * 0.37)) * Number(w.volatility) * 0.7)
    cross()
    if (n % 6 === 0) requote()
    if (n % 9 === 4 && w.markets[0].orders.length) {
      // A crowd taker lifts part of a quote; the Maker hedges it on sim_b.
      const m = w.markets[0], o = m.orders[n % 2]
      fill(m, o, 0.02, true)
      hedge(w.markets[1], o.side === 1 ? -1 : 1, 0.02)
    }
  }
  for (const f of w.faults) {
    if (n % 3 === 0) {
      f.applied++
      record({ type: 'fault', kind: f.fault.kind, account: f.fault.account ?? 'sim_a', market: f.fault.market, method: f.fault.method ?? (f.fault.stream ? `${f.fault.stream}_stream` : 'place_orders') })
    }
  }
  publish(seq)
  handleSimMessage({ t: 'sim_checks', checks: checks() })
}

// ── the mock's `/api/sim` ────────────────────────────────────────────────────

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const noContent = () => new Response(null, { status: 204 })

function addFault(fault: FaultReq, label: string | null): FaultData {
  const data: FaultData = { id: ++w.faultIds, fault: { ...FAULT_DEFAULTS, ...fault }, label, added_at: at(), applied: 0, live: true }
  w.faults.push(data)
  control('fault_add', fault.market ?? fault.account ?? null, `#${data.id} ${fault.kind}${label ? ` (${label})` : ''}`)
  return data
}

function kill(process: string, id: string, restart: boolean): Response {
  const t = get(liveTasks).find(x => x.process === process && x.id === id)
  if (!t) return json({ detail: `no task ${process}/${id}` }, 404)
  if (t.status !== 'running') return json({ detail: `${t.key} is ${t.status}, not running` }, 409)
  record({ type: 'kill', task: t.key, restart, actor: 'ui' })
  upsertTask(restart
    ? { ...t, attempt: t.attempt + 1, started_at: new Date().toISOString() }
    : { ...t, status: 'stopped', stop_reason: 'requested', stopped_at: new Date().toISOString() })
  return noContent()
}

const STATIC = new Set(['events', 'assets', 'mid', 'volatility', 'markets', 'crowd', 'regenerate', 'faults', 'checks', 'reset', 'tasks', 'kill'])

/** Answer one `/api/sim` request against the world. */
function route(method: string, parts: string[], params: URLSearchParams, body: Record<string, unknown>): Response {
  // `assets/:/mid` and the like: the route's static segments, with `:` for each argument.
  const shape = parts.map(p => STATIC.has(p) ? p : ':').join('/')
  const [name, id] = parts.filter(p => !STATIC.has(p))
  switch (`${method} ${shape}`) {
    case 'GET ':
      return json(snapshot())
    case 'GET events': {
      const before = params.get('before'), limit = Number(params.get('limit') ?? 500)
      const older = w.events.filter(e => before === null || e.seq < Number(before))
      return json(older.slice(-limit))
    }
    case 'POST assets/:/mid': {
      const old = w.mid
      w.mid = body.mid !== undefined ? Number(body.mid) : w.mid * (1 + Number(body.move))
      const pct = ((w.mid / old - 1) * 100).toFixed(2)
      control(body.mid !== undefined ? 'set_mid' : 'move_mid', name, `${name} ${px(old)} → ${px(w.mid)} (${Number(pct) >= 0 ? '+' : ''}${pct}%)`)
      cross()
      return json(assetData())
    }
    case 'PUT assets/:/volatility':
      control('volatility', name, `${name} volatility ${w.volatility} → ${body.volatility}`)
      w.volatility = String(body.volatility)
      return json(assetData())
    case 'PATCH markets/:': {
      const m = w.markets.find(x => x.id === name)
      if (!m) return json({ detail: `unknown market ${name}` }, 404)
      m.book = { ...m.book, ...body } as BookConfigData
      control('book', name, Object.entries(body).map(([k, v]) => `${k} ${v}`).join(', '))
      return json(marketData(m))
    }
    case 'PUT crowd':
      w.paused = Boolean(body.paused)
      control(w.paused ? 'pause' : 'resume', null, w.paused ? 'crowd paused' : 'crowd resumed')
      return json({ paused: w.paused })
    case 'POST crowd/regenerate':
      control('regenerate', null, 'every book rebuilt around its mid')
      cross()
      return noContent()
    case 'GET faults':
      return json(state().faults)
    case 'POST faults':
      return json(addFault(body.fault as FaultReq, (body.label as string | null) ?? null), 201)
    case 'DELETE faults/:': {
      const id = Number(name)
      w.faults = w.faults.filter(f => f.id !== id)
      control('fault_remove', null, `#${id}`)
      return noContent()
    }
    case 'DELETE faults':
      control('faults_clear', null, `${w.faults.length} removed`)
      w.faults = []
      return noContent()
    case 'GET checks':
      return json(checks())
    case 'POST checks/reset':
      w.since = at()
      w.first_failed = {}
      control('checks_reset', null, 'checks restarted from now')
      return json(checks())
    case 'POST tasks/:/:/kill':
      return kill(name, id, body.restart !== false)
    default:
      return json({ detail: `mock: no route ${method} /api/sim/${parts.join('/')}` }, 404)
  }
}

/** Show the sim fixture: fill the sim stores, tick them every second, and answer `/api/sim` calls. */
export function startSimMock(): { destroy(): void } {
  w = {
    t0: Date.now(), paused: false, mid: 60000, volatility: '0.0002',
    markets: ACCOUNTS.map((account, i) => ({
      id: MARKETS[i], account, book: { ...BOOK, basis: ['0', '0.0002', '-0.0001'][i] },
      position: [0.04, -0.04, 0][i], entry: [59990, 60004, 0][i], orders: [],
    })),
    faults: [], faultIds: 0, events: [], since: 0, first_failed: {}, orderIds: 88410, tradeIds: 5120,
  }
  requote()
  addFault({ kind: 'latency', account: 'sim_b', seconds: 0.2, jitter: 0.05 }, null)
  handleSimMessage(snapshot())

  const real = window.fetch
  window.fetch = async (input, init) => {
    const url = new URL(typeof input === 'string' ? input : input instanceof URL ? input.href : input.url, location.href)
    const m = url.pathname.match(/^\/api\/sim(?:\/(.*))?$/)
    if (!m) return real(input, init)
    const parts = (m[1] ?? '').split('/').filter(Boolean).map(decodeURIComponent)
    const body = init?.body ? JSON.parse(String(init.body)) as Record<string, unknown> : {}
    const seq = w.events.length
    const res = route(init?.method ?? 'GET', parts, url.searchParams, body)
    publish(seq)
    handleSimMessage({ t: 'sim_checks', checks: checks() })
    return res
  }

  let n = 0
  const timer = setInterval(() => tick(++n), 1000)
  return {
    destroy() {
      clearInterval(timer)
      window.fetch = real
    },
  }
}
