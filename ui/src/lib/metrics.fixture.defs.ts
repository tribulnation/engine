// Metric definitions of the `?mock=1` fixture: the engine's built-in and std catalogue
// and a strategy's first plug-ins.

import type { Bands, DiagramDecl, Group, Label, MetricDecl, MetricKind, Unit } from './metrics'

type Opts = {
  labels?: Label[]
  text: string
  formula?: string
  example: number
  diagram?: DiagramDecl
  bands?: Bands
  range?: [number, number]
  extra?: { name: string, values: string[] }
  every?: number
}

const GROUPS: Record<string, Group> = { proc: 'engine', worker: 'engine', metrics: 'engine', task: 'tasks', venue: 'venues' }

function m(name: string, kind: MetricKind, unit: Unit, o: Opts, group: Group = GROUPS[name.split('.')[0]] ?? 'std'): MetricDecl {
  return {
    id: name, name, group, kind, unit, labels: o.labels ?? [], bands: o.bands ?? null, range: o.range ?? null, def_hash: `h-${name}`,
    extra: o.extra ?? null, every: o.every ?? null,
    scope: name.startsWith('proc.') || name.startsWith('worker.') || name.startsWith('metrics.') ? 'process' : 'task',
    explain: { text: o.text, formula: o.formula ?? null, example: o.example, diagram: o.diagram ?? null },
  }
}

const dia = (template: string, bindings: Record<string, string> = {}): DiagramDecl => ({ template, bindings })
const VENUE: Label[] = ['account', 'venue', 'market']

export const BUILTIN: MetricDecl[] = [
  m('proc.loop_lag', 'histogram', 's', {
    text: 'How late the event loop runs a callback that was due. Long blocking code in any task delays every task in the process.',
    formula: 'lag = t_run − t_due', example: 0.004,
    bands: { on: 'p99', warn: 0.05, bad: 0.2, worse: 'higher' },
  }),
  m('proc.cpu', 'gauge', 'ratio', {
    text: 'Share of one CPU core the process used over the window.',
    formula: 'cpu = Δ(user + system time) / Δwall', example: 0.23,
    diagram: dia('ratio', { part: 'busy', whole: 'one core', window: '10 s' }),
    bands: { on: 'mean', warn: 0.8, bad: 0.95, worse: 'higher' },
  }),
  m('proc.rss', 'gauge', 'bytes', {
    text: 'Resident memory of the process: what it really holds in RAM.', example: 410 * 2 ** 20,
  }),
  m('proc.gc_pause', 'histogram', 's', {
    text: 'Time Python\'s garbage collector stopped the process. Every task waits while it runs.', example: 0.0008,
  }),
  m('worker.rpc', 'histogram', 's', {
    text: 'Round trip of a call from the manager to a task in a worker process.', example: 0.0012,
    diagram: dia('latency', { start: 'manager sends', end: 'worker replies' }),
  }),
  m('worker.replica', 'histogram', 's', {
    text: 'Delay before a State change in a worker reaches its replica in the manager.', example: 0.0021,
    diagram: dia('latency', { start: 'State set', end: 'replica updated' }),
  }),
  m('metrics.dropped', 'counter', 'count', {
    text: 'Samples the engine refused: wrong label keys, NaN or inf, or too many label sets per metric.', example: 0,
    diagram: dia('rate', { event: 'dropped sample', window: '1 min' }),
  }),
  m('task.up', 'gauge', 'bool', {
    text: 'Whether the task is running. Down time between restarts shows as gaps under 1.',
    formula: 'up = 1 while an attempt runs', example: 1,
    diagram: dia('ratio', { part: 'up', whole: 'time', window: '15 min' }),
    bands: { on: 'last', warn: 0.5, bad: 0.5, worse: 'lower' },
  }),
  m('task.restarts', 'counter', 'count', {
    text: 'Attempts the restart policy started after the task failed.', example: 0.0003,
    diagram: dia('rate', { event: 'restart', window: '1 h' }),
    bands: { on: 'rate', warn: 1 / 3600, bad: 3 / 3600, worse: 'higher' },
  }),
  m('task.errors', 'counter', 'count', {
    text: 'Failed attempts: the task raised and the attempt ended.', example: 0,
    diagram: dia('rate', { event: 'error', window: '1 h' }),
  }),
  m('task.log_warnings', 'counter', 'count', { text: 'Warning log lines the task wrote.', example: 0.02 }),
  m('task.log_errors', 'counter', 'count', { text: 'Error log lines the task wrote, failed or not.', example: 0.001 }),
  m('task.loop_time', 'histogram', 's', {
    text: 'Time one pass of a task loop body takes, over all of the task\'s loops.', example: 0.0018,
    diagram: dia('latency', { start: 'loop body starts', end: 'body returns' }),
    bands: { on: 'p99', warn: 0.25, bad: 1, worse: 'higher' },
  }),
  m('task.handler_time', 'histogram', 's', {
    text: 'Time one event handler call takes, over all of the task\'s handlers.', example: 0.0004,
    diagram: dia('latency', { start: 'event in', end: 'handler done' }),
  }),
  m('task.inbox_depth', 'gauge', 'count', {
    text: 'Most events waiting in any of the task\'s inboxes during the window. A rising depth means the task falls behind its inputs.',
    example: 3, diagram: dia('level'),
  }),
  m('task.inbox_overflows', 'counter', 'count', {
    text: 'Events dropped because an inbox was full.', example: 0,
    diagram: dia('rate', { event: 'overflow', window: '1 min' }),
  }),
  m('venue.placed', 'counter', 'count', { labels: VENUE, text: 'Orders placed on the venue.', example: 0.4, diagram: dia('rate', { event: 'order placed', window: '1 min' }) }),
  m('venue.replaced', 'counter', 'count', { labels: VENUE, text: 'Orders amended in place. Together with cancels, these are requotes.', example: 1.2 }),
  m('venue.cancelled', 'counter', 'count', { labels: VENUE, text: 'Orders cancelled.', example: 0.3 }),
  m('venue.calls', 'counter', 'count', {
    labels: VENUE, text: 'Every SDK call the task made, write or read, each retry try included.', example: 2.4,
    formula: 'calls = writes + reads',
    diagram: dia('rate', { event: 'call', window: '1 min' }),
  }),
  m('venue.write_rtt', 'histogram', 's', {
    labels: VENUE, text: 'Time from sending an order write to the venue\'s reply.', example: 0.024,
    formula: 'rtt = t_reply − t_send',
    diagram: dia('latency', { start: 'order sent', end: 'venue acks' }),
    bands: { on: 'p99', warn: 0.25, bad: 0.6, worse: 'higher' },
  }),
  m('venue.read_rtt', 'histogram', 's', {
    labels: VENUE, text: 'Time from a read call to the venue\'s reply.', example: 0.012,
    diagram: dia('latency', { start: 'request sent', end: 'reply' }),
  }),
  m('venue.errors', 'counter', 'count', { labels: VENUE, text: 'Venue calls that failed for any other reason (network, server errors).', example: 0 }),
  m('venue.rate_limited', 'counter', 'count', { labels: VENUE, text: 'Calls the venue refused for its rate limit.', example: 0 }),
  m('venue.rejected', 'counter', 'count', {
    labels: VENUE, text: 'Orders the venue rejected (price, size, margin).', example: 0.008,
    diagram: dia('ratio', { part: 'rejected', whole: 'placed', window: '1 min' }),
  }),
]

const POOL: Label[] = ['account', 'market']
export const STD: MetricDecl[] = [
  m('fills', 'counter', 'count', { labels: POOL, text: 'Fills of the account, deduped on trade id across sources and restarts.', example: 0.2, diagram: dia('rate', { event: 'fill', window: '1 min' }) }),
  m('fill.notional', 'counter', 'quote', { labels: POOL, text: 'Traded value of those fills, in each market\'s quote currency. Never summed across quotes.', example: 120 }),
  m('fill.lag', 'histogram', 's', {
    labels: POOL, text: 'How long after the venue stamped a fill the Orders received it.', example: 0.03,
    formula: 'received - fill.time',
    diagram: dia('latency', { start: 'venue fill time', end: 'fill received' }),
    bands: { on: 'p90', warn: 0.5, bad: 2, worse: 'higher' },
  }),
  m('fill.lag_skewed', 'counter', 'count', { labels: POOL, text: 'Fills received before their venue time: clocks disagree.', example: 0 }),
  m('fill_feed.down_s', 'gauge', 's', {
    labels: POOL, text: "Seconds the Orders's fill feed has been down, 0 while up.", example: 0, every: 5,
    formula: "now - fills_since while fills == 'down'",
    bands: { on: 'max', warn: 10, bad: 60, worse: 'higher' },
  }),
  m('collateral.age', 'gauge', 's', {
    labels: POOL, text: 'Seconds since the collateral bucket was last refreshed.', example: 0.6, every: 1,
    formula: 'now - bucket.refreshed', bands: { on: 'max', warn: 10, bad: 60, worse: 'higher' },
  }),
  m('book.age', 'gauge', 's', {
    labels: ['market'], text: "Age of the market's book snapshot. Push-on-change books age on quiet markets while healthy.", example: 0.4, every: 5,
    formula: 'now - book.time', bands: { on: 'max', warn: 10, bad: 60, worse: 'higher' },
  }),
  m('collateral.margin_ratio', 'gauge', 'ratio', {
    labels: POOL, text: 'Maintenance margin over equity per margin pool or isolated market. The venue liquidates at 100%.',
    formula: 'min(mm / equity, 10); 0 when mm = 0', example: 0.31, every: 30,
    diagram: dia('ratio', { part: 'maintenance margin', whole: 'equity', window: 'now' }),
    bands: { on: 'last', warn: 0.5, bad: 0.75, worse: 'higher' },
  }),
]

const REASONS = ['hedge_gate', 'fill_burst', 'signal_lag', 'signal_jump', 'stale_book', 'warmup', 'reduce_only', 'unit_mismatch', 'no_hedger', 'no_size', 'other']
export const PLUGINS: Record<string, MetricDecl[]> = {
  'hedger': [
    m('unhedged_quote', 'gauge', 'quote', {
      text: 'The `unhedged` State in the first hedge book\'s quote currency, signed. Either sign is risk.',
      formula: 'unhedged × unit price', example: -150, every: 2, diagram: dia('level'),
      bands: { on: 'last', warn: 300, bad: 1000, worse: 'higher', abs: true },
    }),
  ],
  'market-maker': [
    m('fill_edge', 'histogram', 'bps', {
      range: [-20, 40], text: 'Edge of each fill against the hedge price at fill time, net of fees. Not realised edge.',
      formula: 'side × (hedge − fill net of maker fee) / mid × 1e4', example: 1.8,
      diagram: dia('distance', { a: 'our fill', b: 'hedge price' }),
      bands: { on: 'p50', warn: 6, bad: 4, worse: 'lower' },
    }),
    m('quote_edge', 'histogram', 'bps', {
      range: [-20, 40], text: 'Edge of each quote sent, net of fees. Informational: quotes are priced at the floor.',
      formula: 'edge_bps of each quote sent', example: 2, diagram: dia('histogram'),
    }),
    m('cancel_race', 'histogram', 's', {
      range: [-0.05, 0.1], text: 'Venue fill time minus our cancel send time, for fills after a cancel.',
      formula: 'venue fill time − cancel sent', example: 0.02,
      diagram: dia('latency', { start: 'cancel sent', end: 'fill at venue' }),
    }),
    m('quoting', 'gauge', 'bool', { text: '1 while an order of ours is live; the mean is uptime.', example: 1, every: 5 }),
    m('paused', 'gauge', 'bool', { text: '1 while this guard holds quoting; the mean is its share of downtime.', example: 0, extra: { name: 'reason', values: REASONS } }),
    m('pauses', 'counter', 'count', {
      text: 'Quoting pauses, by the guard that tripped.', example: 0.002, extra: { name: 'reason', values: REASONS },
      diagram: dia('rate', { event: 'pause', window: '1 h' }),
    }),
  ],
}

/** Every definition as `GET /api/metrics` lists them; plug-ins get `<process>:<name>` ids. */
export const DEFS: MetricDecl[] = [
  ...BUILTIN, ...STD,
  ...Object.entries(PLUGINS).flatMap(([owner, ds]) => ds.map(d => ({ ...d, id: `${owner}:${d.name}`, owner, group: 'plugin' as const }))),
]
