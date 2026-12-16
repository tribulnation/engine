// The Sim panel (shown only on a manager over the simulated venue, `tn engine sim`): wire
// shapes of `sim/wire.py`, the sim stores, fault presets and formatting helpers.

import { derived, get, writable } from 'svelte/store'
import { health } from './stores'

// ── wire shapes (`sim/wire.py`) ──────────────────────────────────────────────

/** A decimal, as a JSON string. */
export type Dec = string
/** `1` buy, `-1` sell. */
export type Side = 1 | -1

export type FaultKind =
  | 'latency' | 'ambiguous' | 'reject' | 'rate_limit' | 'partial'
  | 'stall' | 'drop' | 'trades_lag' | 'read_lag' | 'outage'

export type StreamName = 'depth' | 'trades'

export type SimInfo = {
  /** Config path */
  source: string
  seed: number | null
  /** Seconds per tick */
  tick: number
  /** Wall clock of the sim's start */
  started_at: string
  fault_kinds: FaultKind[]
  /** Every `Fault.method` the venue passes, stream ones included */
  methods: string[]
}

export type AssetData = {
  id: string
  mid: Dec
  volatility: Dec
  /** Scripted jumps not applied yet (0 for a plain walk) */
  script_left: number
  markets: string[]
}

/** The editable crowd settings of a market; relative values (0.0001 = 1 bp). */
export type BookConfigData = {
  half_spread: Dec
  level_step: Dec
  level_qty: Dec
  levels: number
  /** The market's current basis */
  basis: Dec
  basis_noise: Dec
  touch_fill: Dec
}

export type LevelData = { price: Dec, qty: Dec }

export type OrderType = 'MARKET' | 'LIMIT' | 'POST_ONLY'

/** A resting order as the venue has it. */
export type OrderData = {
  id: string
  client_id: string | null
  side: Side
  price: Dec
  /** Unsigned, original */
  qty: Dec
  /** Unsigned */
  remaining: Dec
  order_type: OrderType
}

export type MarketData = {
  /** `<account>:perp:<symbol>` */
  id: string
  account: string
  symbol: string
  asset: string
  tick_size: Dec
  step_size: Dec
  book: BookConfigData
  mid: Dec
  /** Merged public book (crowd and resting orders), best first, top 5 */
  bids: LevelData[]
  asks: LevelData[]
  /** Signed, market units */
  position: Dec
  entry: Dec
  /** In placement order */
  orders: OrderData[]
}

export type AccountData = {
  id: string
  venue_id: string
  quote: string
  latency: number
  equity: Dec
  /** Free collateral */
  free: Dec
  /** Initial margin */
  margin: Dec
  markets: string[]
}

export type CrowdData = { paused: boolean }

/** `sim.faults.Fault`, every field. */
export type FaultSpec = {
  kind: FaultKind
  account: string | null
  market: string | null
  method: string | null
  stream: StreamName | null
  probability: number
  count: number | null
  start: number
  duration: number | null
  seconds: number
  jitter: number
  phase: 'request' | 'response'
  applied: 'yes' | 'no' | 'random' | 'cancel'
  applied_after: number
  fraction: Dec
}

export type FaultData = {
  id: number
  fault: FaultSpec
  /** Given when added (the toggle presets); null for config faults */
  label: string | null
  /** Seconds since the sim started */
  added_at: number
  applied: number
  /** Started, within its duration and with applications left */
  live: boolean
}

export type BeliefOrder = {
  /** Venue order id; null while unknown */
  id: string | null
  client_id: string | null
  owner: string | null
  side: Side
  price: Dec
  qty: Dec
  /** `live`, `uncertain` or `reserved` for an `orders` task */
  status: string
}

/** What a task whose id is a sim market believes about it, next to the venue. */
export type BeliefData = {
  market: string
  /** `process/id` */
  task: string
  /** Its `ready` State; null when it declares none */
  ready: boolean | null
  /** Its `position` State; null when unknown or not declared */
  position: Dec | null
  /** Its `orders` State; null when not declared */
  orders: BeliefOrder[] | null
  /** null: skipped (not ready, position unknown or not declared) */
  position_agrees: boolean | null
  /** Id sets equal, ignoring orders without an id; null: skipped */
  orders_agree: boolean | null
  /** Venue order ids the task doesn't list */
  missing: string[]
  /** Ids the task lists that the venue doesn't have */
  unknown: string[]
  /** Seconds since it started disagreeing; null while it agrees or is skipped */
  disagreeing_for: number | null
}

export type SimStateData = {
  /** Seconds since the sim started */
  at: number
  crowd: CrowdData
  assets: AssetData[]
  markets: MarketData[]
  accounts: AccountData[]
  faults: FaultData[]
  beliefs: BeliefData[]
}

type EventBase = {
  /** Index in the sim's event log */
  seq: number
  /** Seconds since the sim started */
  at: number
  /** Wall clock */
  ts: string
}

export type PlacedData = EventBase & {
  type: 'placed'
  account: string
  market: string
  order_id: string
  client_id: string | null
  side: Side
  price: Dec
  qty: Dec
  order_type: OrderType
  ioc: boolean
}

export type CancelledData = EventBase & {
  type: 'cancelled'
  account: string
  market: string
  order_id: string
  client_id: string | null
  remaining: Dec
}

export type RejectedData = EventBase & {
  type: 'rejected'
  account: string
  market: string
  client_id: string | null
  reason: string
}

export type FillData = EventBase & {
  type: 'fill'
  trade_id: string
  account: string
  market: string
  order_id: string
  client_id: string | null
  side: Side
  qty: Dec
  price: Dec
  maker: boolean
  fee: Dec
  /** Account of the other side; null for the crowd */
  counterparty: string | null
  /** The account's position on the market after the fill */
  position: Dec
}

export type SelfTradeData = EventBase & {
  type: 'self_trade'
  account: string
  market: string
  taker_order: string
  maker_order: string
  qty: Dec
  price: Dec
}

export type RuleViolationData = EventBase & {
  type: 'rule_violation'
  account: string
  market: string
  client_id: string | null
  rule: string
}

export type FaultAppliedData = EventBase & {
  type: 'fault'
  kind: FaultKind
  account: string
  market: string | null
  method: string
}

export type KilledData = EventBase & {
  type: 'kill'
  task: string
  restart: boolean
  actor: string
}

export type ControlKind =
  | 'set_mid' | 'move_mid' | 'volatility' | 'book' | 'pause' | 'resume' | 'regenerate'
  | 'fault_add' | 'fault_remove' | 'faults_clear' | 'checks_reset'
  /** The sim run restarted (a new generation over the same or a rebuilt venue) */
  | 'apply'

export type ControlledData = EventBase & {
  type: 'control'
  action: ControlKind
  target: string | null
  detail: string
  actor: string
}

export type EventData =
  | PlacedData | CancelledData | RejectedData | FillData | SelfTradeData
  | RuleViolationData | FaultAppliedData | KilledData | ControlledData

export type EventType = EventData['type']

export type CheckName =
  | 'no_self_trades' | 'no_rule_violations' | 'within_limits'
  | 'exposure_settles' | 'no_overshoot' | 'beliefs_track'

export type CheckData = {
  name: CheckName
  label: string
  /** What it checks with which config */
  detail: string
  /** `off`: not configured */
  status: 'pass' | 'fail' | 'off'
  /** Newest last, at most 50 */
  violations: string[]
  /** All violations, uncapped */
  count: number
  /** `at` of the first failing evaluation since the reset */
  first_failed_at: number | null
  checked_at: number
}

export type GroupData = {
  /** Multiplier per market */
  markets: Record<string, Dec>
  target: Dec
  tolerance: Dec
}

/** The checks' config, with the default groups filled in. */
export type ChecksConfigData = {
  groups: Record<string, GroupData>
  /** `[max_long, max_short]` per market */
  limits: Record<string, [Dec, Dec]>
  settle_within: number
  track_within: number
  interval: number
}

export type ChecksData = {
  /** `at` of the last reset (0: the start) */
  since: number
  config: ChecksConfigData
  checks: CheckData[]
}

export type SimSnapshot = {
  t: 'sim_snapshot'
  info: SimInfo
  state: SimStateData
  checks: ChecksData
  /** The last 500 */
  events: EventData[]
  /** -1 when the log is empty */
  last_seq: number
}

/** Messages of `/api/sim/ws`. */
export type SimMessage = SimSnapshot | {
  t: 'sim_state'
  state: SimStateData
} | {
  /** Events after the last sent; `skipped` older ones were left out (fetch them with `fetchSimEvents`) */
  t: 'sim_events'
  events: EventData[]
  skipped: number
} | {
  t: 'sim_checks'
  checks: ChecksData
} | {
  t: 'ping'
}

/** A fault to add: `kind` and whichever fields differ from `sim.faults.Fault`'s defaults. */
export type FaultReq = Partial<FaultSpec> & { kind: FaultKind }

/** Body of `POST /api/sim/checks/reset`: the config to apply (`sim.config.ChecksConfig`). */
export type ChecksConfigReq = Partial<ChecksConfigData>

// ── stores ───────────────────────────────────────────────────────────────────

/** The manager runs over the simulated venue and mounts `/api/sim`. */
export const simEnabled = derived(health, h => h.status === 'ok' && h.sim === true)

export const simInfo = writable<SimInfo | null>(null)
export const simState = writable<SimStateData | null>(null)
export const simChecks = writable<ChecksData | null>(null)
/** The sim event log as far as seen: sorted by `seq`, without duplicates, the last `SIM_EVENT_LIMIT`. */
export const simEvents = writable<EventData[]>([])
/** Events the websocket left out since the page loaded (a burst of more than 500 in 0.25 s). */
export const simSkipped = writable<number>(0)
/** Each market's crowd settings as first seen, for the Markets tab's Reset. */
export const simBookDefaults = writable<Record<string, BookConfigData>>({})

export type SimTab = 'markets' | 'faults' | 'truth' | 'checks'
export const simTab = writable<SimTab>('markets')

export const SIM_EVENT_LIMIT = 2000

export const failingChecks = derived(simChecks, c => c?.checks.filter(x => x.status === 'fail').length ?? 0)
export const liveFaults = derived(simState, s => s?.faults.filter(f => f.live).length ?? 0)
export const disagreeingBeliefs = derived(
  simState,
  s => s?.beliefs.filter(b => b.position_agrees === false || b.orders_agree === false).length ?? 0,
)

/** Merge events into `simEvents`; also used by "Load older". */
export function addSimEvents(events: EventData[]) {
  if (!events.length) return
  simEvents.update(cur => {
    const bySeq = new Map(cur.map(e => [e.seq, e]))
    for (const e of events) bySeq.set(e.seq, e)
    const all = [...bySeq.values()].sort((a, b) => a.seq - b.seq)
    return all.slice(-SIM_EVENT_LIMIT)
  })
}

function setState(state: SimStateData) {
  simState.set(state)
  const known = get(simBookDefaults)
  const fresh = state.markets.filter(m => !known[m.id])
  if (fresh.length) simBookDefaults.set({ ...known, ...Object.fromEntries(fresh.map(m => [m.id, m.book])) })
}

/** Apply one message of the sim feed (or a polled snapshot) to the stores. */
export function handleSimMessage(msg: SimMessage) {
  switch (msg.t) {
    case 'sim_snapshot':
      // A rebuilt venue numbers its events from 0 again.
      if (get(simInfo)?.started_at !== undefined && get(simInfo)?.started_at !== msg.info.started_at) clearSimEvents()
      simInfo.set(msg.info)
      setState(msg.state)
      simChecks.set(msg.checks)
      addSimEvents(msg.events)
      break
    case 'sim_state':
      setState(msg.state)
      break
    case 'sim_events':
      addSimEvents(msg.events)
      if (msg.skipped) simSkipped.update(n => n + msg.skipped)
      break
    case 'sim_checks':
      simChecks.set(msg.checks)
      break
    case 'ping':
      break
  }
}

/** Forget the event log and what was derived from the old venue's books. */
function clearSimEvents() {
  simEvents.set([])
  simSkipped.set(0)
  simBookDefaults.set({})
}

/** Forget everything the sim feed brought (the manager stopped being a sim). */
export function clearSim() {
  simInfo.set(null)
  simState.set(null)
  simChecks.set(null)
  simEvents.set([])
  simSkipped.set(0)
  simBookDefaults.set({})
}

// ── fault presets ────────────────────────────────────────────────────────────

export type FaultPreset = {
  name: string
  /** `account`: one per account (`market: null`); `market`: one per market */
  scope: 'account' | 'market'
  fault: FaultReq
  /** One line from `sim.faults`' docs */
  hint: string
}

export const FAULT_PRESETS: FaultPreset[] = [
  { name: 'outage', scope: 'account', fault: { kind: 'outage' }, hint: 'outage: every call to the account fails with a network error and its streams cut out' },
  { name: 'latency', scope: 'account', fault: { kind: 'latency', seconds: 1, jitter: 0.2 }, hint: 'latency: every call takes 1 s ± 0.2 s longer, held back before it applies' },
  { name: 'reject', scope: 'market', fault: { kind: 'reject', probability: 0.5 }, hint: 'reject: half the placements are refused by the venue' },
  { name: 'ambiguous', scope: 'market', fault: { kind: 'ambiguous', applied: 'random', probability: 0.2 }, hint: 'ambiguous: the call raises a timeout and may or may not have applied (1 call in 5)' },
  { name: 'partial', scope: 'market', fault: { kind: 'partial', fraction: '0.5' }, hint: 'partial: immediate orders fill only half of what the book would give' },
  { name: 'depth stall', scope: 'market', fault: { kind: 'stall', stream: 'depth', seconds: 3 }, hint: 'stall: the depth stream holds its books back 3 s at a time, back to back while on' },
  { name: 'trades lag', scope: 'market', fault: { kind: 'trades_lag', seconds: 1 }, hint: 'trades_lag: fills reach the trades stream 1 s late' },
  { name: 'trades drop', scope: 'market', fault: { kind: 'drop', stream: 'trades' }, hint: 'drop: the trades stream is cut; subscribers get a network error' },
  { name: 'read lag', scope: 'market', fault: { kind: 'read_lag', seconds: 1.5 }, hint: 'read_lag: positions, open orders and collateral answer as of 1.5 s ago' },
]

/** The label that marks a preset's rule on an account or market. */
export function presetLabel(p: FaultPreset, target: string): string {
  return `preset:${p.name}:${target}`
}

/** A preset's fault on an account (account presets) or a market of the account. */
export function presetFault(p: FaultPreset, account: string, market: string | null): FaultReq {
  return { ...p.fault, account, market: p.scope === 'account' ? null : market }
}

/** `sim.faults.Fault`'s defaults. */
export const FAULT_DEFAULTS: Omit<FaultSpec, 'kind'> = {
  account: null, market: null, method: null, stream: null,
  probability: 1, count: null, start: 0, duration: null,
  seconds: 0, jitter: 0, phase: 'request', applied: 'random', applied_after: 0, fraction: '0.5',
}

/** What a rule does, beyond its kind and scope: only the fields that differ from the defaults. */
export function faultParams(f: FaultSpec): string {
  const parts: string[] = []
  const d = FAULT_DEFAULTS
  if (f.probability !== d.probability) parts.push(`p ${f.probability}`)
  if (f.seconds !== d.seconds) parts.push(`${f.seconds} s`)
  if (f.jitter !== d.jitter) parts.push(`± ${f.jitter} s`)
  if (f.kind === 'latency' && f.phase !== d.phase) parts.push(f.phase)
  if (f.kind === 'ambiguous') parts.push(`applied ${f.applied}${f.applied_after ? ` after ${f.applied_after} s` : ''}`)
  if (f.kind === 'partial') parts.push(`fraction ${f.fraction}`)
  if (f.count !== null) parts.push(`count ${f.count}`)
  if (f.start) parts.push(`from +${f.start} s`)
  if (f.duration !== null) parts.push(`for ${f.duration} s`)
  return parts.join(' · ')
}

/** Where a rule applies: `sim_a:perp:BTC · place_orders · depth`, or `everywhere`. */
export function faultScope(f: FaultSpec): string {
  const where = f.market ?? f.account
  return [where, f.method, f.stream].filter(Boolean).join(' · ') || 'everywhere'
}

// ── formatting ───────────────────────────────────────────────────────────────

/** A relative value in basis points: `0.00015` → `1.5`. */
export function bps(x: Dec | number): string {
  const v = Number(x) * 1e4
  return Number.isFinite(v) ? String(Math.round(v * 100) / 100) : '—'
}

/** Seconds since the sim started: `t+12.3s`. */
export function fmtAt(at: number): string {
  return `t+${at.toFixed(1)}s`
}

/** A side as a word. */
export function sideWord(s: Side): string {
  return s === 1 ? 'buy' : 'sell'
}

/** A decimal string without trailing zeros: `0.1000` → `0.1`. */
export function dec(x: Dec | null | undefined): string {
  if (x === null || x === undefined) return '—'
  return /\./.test(x) ? x.replace(/\.?0+$/, '') : x
}

/** A price at its market's tick precision: `60586` → `60586.0` for a 0.1 tick. */
export function fmtPrice(p: Dec, tick: Dec): string {
  const places = dec(tick).split('.')[1]?.length ?? 0
  return Number(p).toFixed(places)
}

/** One line per event, without its time: `sim_a:perp:BTC fill buy 0.1 @ 60012.3 maker → +0.1`. */
export function fmtEvent(e: EventData): string {
  switch (e.type) {
    case 'placed':
      return `${e.market} placed ${sideWord(e.side)} ${dec(e.qty)} @ ${dec(e.price)} ${e.order_type.toLowerCase()}${e.ioc ? ' ioc' : ''} #${e.order_id}`
    case 'cancelled':
      return `${e.market} cancelled #${e.order_id} (${dec(e.remaining)} left)`
    case 'rejected':
      return `${e.market} rejected${e.client_id ? ` ${e.client_id}` : ''}: ${e.reason}`
    case 'fill':
      return `${e.market} fill ${sideWord(e.side)} ${dec(e.qty)} @ ${dec(e.price)} ${e.maker ? 'maker' : 'taker'}${e.counterparty ? ` vs ${e.counterparty}` : ''} → ${dec(e.position)}`
    case 'self_trade':
      return `${e.market} SELF-TRADE ${dec(e.qty)} @ ${dec(e.price)}: #${e.taker_order} hit own #${e.maker_order}`
    case 'rule_violation':
      return `${e.market} rule violation${e.client_id ? ` ${e.client_id}` : ''}: ${e.rule}`
    case 'fault':
      return `fault ${e.kind} on ${e.market ?? e.account} ${e.method}`
    case 'kill':
      return `${e.actor} killed ${e.task}${e.restart ? ', restarting' : ', stays down'}`
    case 'control':
      if (e.action === 'apply') return `${e.actor} applied new code: ${e.detail.replace(/^apply: /, '')}`
      return `${e.actor} ${e.action.replace('_', ' ')}${e.target ? ` ${e.target}` : ''}: ${e.detail}`
  }
}

/** The market an event concerns, if any. */
export function eventMarket(e: EventData): string | null {
  return 'market' in e ? e.market : null
}

/** Colour class of an event type (a `.chip` modifier). */
export function eventColor(e: EventData): string {
  switch (e.type) {
    case 'fill': return e.maker ? 'c-green' : 'c-cyan'
    case 'placed': case 'cancelled': return ''
    case 'rejected': return 'c-orange'
    case 'self_trade': case 'rule_violation': return 'c-red'
    case 'fault': return 'c-yellow'
    case 'kill': return 'c-purple'
    case 'control': return 'c-blue'
  }
}
