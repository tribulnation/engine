// The Graph page's two graphs (process types from their declarations, live tasks from their
// targets) and their layered layout: dependents above what they require.

import type { Process, ProcessDecl, RequireDecl, Task, TaskStatus } from './types'

/** A box of the graph: a process type or a task. */
export type GraphNode = {
  /** Process name or task key */
  id: string
  title: string
  subtitle: string
  /** Task status; `missing` for a target no live task matches */
  status?: TaskStatus | 'missing'
  /** Row names: State names on a task, summary lines on a type */
  rows: string[]
}

/** A requirement: from the dependent to the process or task it requires. */
export type GraphEdge = {
  from: string
  to: string
  /** Requirement name, with `[]` for a `require_all` */
  name: string
  /** `calls take`, `reads orders, room`, `wake orders`, `on fills`: one line per kind of use */
  uses: string[]
  optional: boolean
  /** Tooltip: the requirement's key, flags and doc */
  title: string
}

export type Graph = { nodes: GraphNode[], edges: GraphEdge[] }

/** Which edge labels to draw. */
export type LabelMode = 'uses' | 'names' | 'none'

// ── graphs ───────────────────────────────────────────────────────────────────

function unique<T>(xs: T[]): T[] {
  return [...new Set(xs)]
}

/** One line per kind of use a requirement declares; `wake` and `on` come from the loops and handlers. */
export function usesOf(decl: ProcessDecl, r: RequireDecl): string[] {
  const on = unique(decl.handlers.filter(h => h.source.require === r.name).map(h => h.source.member))
  const wake = unique(decl.loops.flatMap(l => l.wake).filter(w => w.require === r.name).map(w => w.member))
  const lines: [string, string[]][] = [['calls', r.calls ?? []], ['reads', r.reads ?? []], ['wake', wake], ['on', on]]
  return lines.filter(([, names]) => names.length).map(([kind, names]) => `${kind} ${names.join(', ')}`)
}

/** `when ready · colocate · optional · calls unchecked`, the flags a requirement sets. */
export function flagsOf(r: RequireDecl): string[] {
  return [
    ...(r.when ? [`when ${r.when}`] : []),
    ...(r.colocate ? ['colocate'] : []),
    ...(r.optional ? ['optional'] : []),
    ...(r.calls === null ? ['calls unchecked'] : []),
    ...(r.reads === null ? ['reads unchecked'] : []),
  ]
}

function declEdge(decl: ProcessDecl, r: RequireDecl, from: string, to: string): GraphEdge {
  const flags = flagsOf(r)
  return {
    from,
    to,
    name: r.all ? `${r.name}[]` : r.name,
    uses: usesOf(decl, r),
    optional: r.optional,
    title: [`${r.name}: ${r.type}${r.all ? '[]' : ''} = ${r.key}`, flags.join(' · '), r.doc ?? ''].filter(Boolean).join('\n'),
  }
}

function plural(n: number, word: string): string {
  return `${n} ${word}${n === 1 ? '' : 's'}`
}

/** The process-type graph, from each process's declaration. */
export function typeGraph(procs: Process[]): Graph {
  const nodes = procs.map(p => {
    const d = p.declaration
    return {
      id: p.name,
      title: p.name,
      subtitle: d.type,
      rows: [`${plural(d.rpcs.length, 'RPC')} · ${plural(d.states.length, 'State')} · ${plural(d.streams.length, 'Stream')}`],
    }
  })
  const edges = procs.flatMap(p => p.declaration.requires.map(r => declEdge(p.declaration, r, p.name, r.process)))
  return { nodes, edges }
}

/** Names of a process's dashboard States, in declaration order. */
export function uiStates(p: Process | undefined): string[] {
  return (p?.declaration.states ?? []).filter(s => s.ui).map(s => s.name)
}

/** Rows a task node shows: its first dashboard States. */
const TASK_ROWS = 3

function splitKey(key: string): [string, string] {
  const i = key.indexOf('/')
  return [key.slice(0, i), key.slice(i + 1)]
}

/** The instance graph: live tasks, wired by their `targets`; a target no live task matches is a `missing` node. */
export function instanceGraph(tasks: Task[], procs: Process[]): Graph {
  const byName = new Map(procs.map(p => [p.name, p]))
  const nodes: GraphNode[] = tasks.map(t => ({
    id: t.key,
    title: t.id,
    subtitle: t.process,
    status: t.status,
    rows: uiStates(byName.get(t.process)).slice(0, TASK_ROWS),
  }))
  const live = new Set(nodes.map(n => n.id))
  const edges: GraphEdge[] = []
  for (const t of tasks) {
    const decl = byName.get(t.process)?.declaration
    for (const target of t.targets ?? []) {
      const r = decl?.requires.find(r => r.name === target.requirement)
      edges.push(decl && r ? declEdge(decl, r, t.key, target.key) : {
        from: t.key, to: target.key, name: target.requirement, uses: [], optional: false, title: target.requirement,
      })
      if (!live.has(target.key)) {
        const [process, id] = splitKey(target.key)
        nodes.push({ id: target.key, title: id, subtitle: process, status: 'missing', rows: [] })
        live.add(target.key)
      }
    }
  }
  return { nodes, edges }
}

// ── layout ───────────────────────────────────────────────────────────────────

/** Approximate advance of one monospace character, per pixel of font size. */
const CHAR = 0.6
const LABEL_FONT = 10.5
const LABEL_LINE = 13
const LABEL_PAD = 4
const NODE_GAP = 28
const DUMMY_WIDTH = 12
const GAP_MIN = 44
const GAP_PAD = 16
const MARGIN = 16
/** Isolated nodes (no edge at all) are laid out in rows of this many under the graph. */
const ISOLATED_PER_ROW = 5

export type Size = { width: number, height: number }

export type PlacedNode = GraphNode & { x: number, y: number, width: number, height: number }

export type PlacedLabel = { x: number, y: number, width: number, height: number, lines: string[] }

export type PlacedEdge = GraphEdge & {
  /** SVG path data */
  d: string
  label: PlacedLabel | null
}

/** Coordinates may be negative where a label hangs left: draw with the viewBox `left 0 width height`. */
export type Layout = { nodes: PlacedNode[], edges: PlacedEdge[], left: number, width: number, height: number }

/** Lines an edge's label shows in a mode. */
export function labelLines(e: GraphEdge, mode: LabelMode): string[] {
  return mode === 'none' ? [] : mode === 'names' ? [e.name] : [e.name, ...e.uses]
}

function labelSize(lines: string[]): Size {
  const longest = Math.max(0, ...lines.map(l => l.length))
  return { width: longest * LABEL_FONT * CHAR + 2 * LABEL_PAD, height: lines.length * LABEL_LINE + LABEL_PAD }
}

/** Rank of each node: the longest path from a node nobody requires, so requirements sit below every dependent. */
function ranks(ids: string[], edges: { from: string, to: string }[]): Map<string, number> {
  const indegree = new Map(ids.map(id => [id, 0]))
  const out = new Map<string, string[]>(ids.map(id => [id, []]))
  for (const e of edges) {
    out.get(e.from)!.push(e.to)
    indegree.set(e.to, indegree.get(e.to)! + 1)
  }
  const rank = new Map(ids.map(id => [id, 0]))
  const queue = ids.filter(id => indegree.get(id) === 0)
  const done = new Set<string>()
  while (queue.length) {
    const id = queue.shift()!
    done.add(id)
    for (const to of out.get(id)!) {
      rank.set(to, Math.max(rank.get(to)!, rank.get(id)! + 1))
      indegree.set(to, indegree.get(to)! - 1)
      if (indegree.get(to) === 0) queue.push(to)
    }
  }
  // A cycle (the runtime refuses them, so only from bad data) keeps its nodes below the rest.
  const deepest = Math.max(0, ...rank.values())
  ids.filter(id => !done.has(id)).forEach((id, i) => rank.set(id, deepest + 1 + i))
  return rank
}

type Slot = { id: string, rank: number, width: number, height: number, x: number, dummy: boolean }

/** Order of each rank's slots, by the barycenter of their neighbours in the rank above, then below. */
function order(layers: Slot[][], up: Map<string, string[]>, down: Map<string, string[]>) {
  const index = new Map<string, number>()
  const reindex = () => layers.forEach(l => l.forEach((s, i) => index.set(s.id, i)))
  const sweep = (layer: Slot[], neighbours: Map<string, string[]>) => {
    const centre = new Map(layer.map((s, i) => {
      const ns = neighbours.get(s.id) ?? []
      return [s.id, ns.length ? ns.reduce((a, n) => a + index.get(n)!, 0) / ns.length : i]
    }))
    layer.sort((a, b) => centre.get(a.id)! - centre.get(b.id)!)
    layer.forEach((s, i) => index.set(s.id, i))
  }
  reindex()
  for (let pass = 0; pass < 2; pass++) {
    for (let r = 1; r < layers.length; r++) sweep(layers[r], up)
    for (let r = layers.length - 2; r >= 0; r--) sweep(layers[r], down)
  }
}

/** Place a rank's slots near the centres of their neighbours, in order and without overlaps. */
function align(layer: Slot[], neighbours: Map<string, string[]>, centreOf: Map<string, number>) {
  const wanted = layer.map(s => {
    const ns = (neighbours.get(s.id) ?? []).filter(n => centreOf.has(n))
    return ns.length ? ns.reduce((a, n) => a + centreOf.get(n)!, 0) / ns.length - s.width / 2 : s.x
  })
  let end = -Infinity
  layer.forEach((s, i) => {
    s.x = Math.max(wanted[i], end + NODE_GAP)
    end = s.x + s.width
  })
  // Pushing right only drifts the rank; shift it back by the mean drift, which keeps the gaps.
  const drift = layer.reduce((a, s, i) => a + s.x - wanted[i], 0) / (layer.length || 1)
  layer.forEach(s => { s.x -= drift })
  layer.forEach(s => centreOf.set(s.id, s.x + s.width / 2))
}

/** Fraction of a vertical-tangent cubic's width covered at a fraction of its height. */
function widthAt(fy: number): number {
  let lo = 0
  let hi = 1
  for (let i = 0; i < 24; i++) {
    const t = (lo + hi) / 2
    if (1.5 * t - 1.5 * t * t + t * t * t < fy) lo = t
    else hi = t
  }
  const t = (lo + hi) / 2
  return 3 * t * t - 2 * t * t * t
}

function curve(points: [number, number][]): string {
  let d = `M${points[0][0]},${points[0][1]}`
  for (let i = 1; i < points.length; i++) {
    const [x0, y0] = points[i - 1]
    const [x1, y1] = points[i]
    const ym = (y0 + y1) / 2
    d += x0 === x1 ? ` L${x1},${y1}` : ` C${x0},${ym} ${x1},${ym} ${x1},${y1}`
  }
  return d
}

/**
 * Layered layout: rank by longest path, dummy slots for edges spanning ranks, two
 * barycenter passes for the order, then coordinates; labels sit in the gap under their
 * edge's source, stacked in lanes where they would overlap.
 */
export function layout(graph: Graph, size: (n: GraphNode) => Size, mode: LabelMode): Layout {
  const nodes = [...graph.nodes].sort((a, b) => a.id.localeCompare(b.id))
  const byId = new Map(nodes.map(n => [n.id, n]))
  const edges = graph.edges.filter(e => byId.has(e.from) && byId.has(e.to) && e.from !== e.to)
  const linked = new Set(edges.flatMap(e => [e.from, e.to]))
  const connected = nodes.filter(n => linked.has(n.id))
  const isolated = nodes.filter(n => !linked.has(n.id))

  const rank = ranks(connected.map(n => n.id), edges)
  const depth = connected.length ? Math.max(...rank.values()) + 1 : 0
  const slots = new Map<string, Slot>()
  const layers: Slot[][] = Array.from({ length: depth }, () => [])
  const add = (s: Slot) => { slots.set(s.id, s); layers[s.rank].push(s) }
  for (const n of connected) add({ id: n.id, rank: rank.get(n.id)!, ...size(n), x: 0, dummy: false })
  isolated.forEach((n, i) => {
    const r = depth + Math.floor(i / ISOLATED_PER_ROW)
    if (!layers[r]) layers[r] = []
    add({ id: n.id, rank: r, ...size(n), x: 0, dummy: false })
  })

  // Each edge becomes a chain of slots, one per rank it crosses.
  const up = new Map<string, string[]>()
  const down = new Map<string, string[]>()
  const link = (a: string, b: string) => {
    down.set(a, [...(down.get(a) ?? []), b])
    up.set(b, [...(up.get(b) ?? []), a])
  }
  const chains = edges.map((e, i) => {
    const chain = [e.from]
    for (let r = rank.get(e.from)! + 1; r < rank.get(e.to)!; r++) {
      const id = `\u0000${i}:${r}`
      add({ id, rank: r, width: DUMMY_WIDTH, height: 0, x: 0, dummy: true })
      chain.push(id)
    }
    chain.push(e.to)
    chain.slice(1).forEach((b, j) => link(chain[j], b))
    return chain
  })

  order(layers.slice(0, depth), up, down)
  const centreOf = new Map<string, number>()
  layers.forEach(layer => align(layer, new Map(), centreOf))
  for (let pass = 0; pass < 2; pass++) {
    for (let r = 1; r < depth; r++) align(layers[r], up, centreOf)
    for (let r = depth - 2; r >= 0; r--) align(layers[r], down, centreOf)
  }
  const leftmost = Math.min(...[...slots.values()].map(s => s.x))
  slots.forEach(s => { s.x += MARGIN - leftmost })

  // Edge ends spread along the node's bottom (sources) and top (targets), ordered by where they head.
  const ends = new Map<string, number>()
  const spread = (id: string, others: string[], side: 'out' | 'in') => {
    const s = slots.get(id)!
    const towards = (k: string) => slots.get(k.slice(k.indexOf('>') + 1))!.x
    const sorted = [...others].sort((a, b) => towards(a) - towards(b))
    const span = s.dummy ? 0 : s.width * (others.length > 4 ? 0.85 : 0.6)
    sorted.forEach((k, i) => ends.set(`${side}:${k}`, s.x + s.width / 2 + (sorted.length > 1 ? span * (i / (sorted.length - 1) - 0.5) : 0)))
  }
  const firstHops = new Map<string, string[]>()
  const lastHops = new Map<string, string[]>()
  chains.forEach((c, i) => {
    firstHops.set(c[0], [...(firstHops.get(c[0]) ?? []), `${i}>${c[1]}`])
    lastHops.set(c[c.length - 1], [...(lastHops.get(c[c.length - 1]) ?? []), `${i}>${c[c.length - 2]}`])
  })
  firstHops.forEach((ks, id) => spread(id, ks, 'out'))
  lastHops.forEach((ks, id) => spread(id, ks, 'in'))

  // Labels go in the gap under their source, in lanes of equal height; a label's x follows its
  // edge at its lane's height, so lanes are assigned for a lane count, adding lanes until all fit.
  type Pending = { edge: number, x0: number, x1: number, drop: number, size: Size, lines: string[], lane: number, cx: number }
  const heightOf = (r: number) => Math.max(0, ...layers[r].map(s => s.height))
  const gaps: Pending[][] = layers.map(() => [])
  chains.forEach((c, i) => {
    const lines = labelLines(edges[i], mode)
    if (!lines.length) return
    const from = slots.get(c[0])!
    const next = slots.get(c[1])!
    const x0 = ends.get(`out:${i}>${c[1]}`)!
    const x1 = c.length === 2 ? ends.get(`in:${i}>${c[0]}`)! : next.x + next.width / 2
    const drop = heightOf(from.rank) - from.height
    gaps[from.rank].push({ edge: i, x0, x1, drop, size: labelSize(lines), lines, lane: 0, cx: 0 })
  })
  const laneHeight = gaps.map(labels => Math.max(0, ...labels.map(l => l.size.height)) + 4)
  const gapOf = (r: number, lanes: number) => Math.max(GAP_MIN, lanes * laneHeight[r] + 2 * GAP_PAD)
  const laneCount = gaps.map((labels, r) => {
    const sorted = [...labels].sort((a, b) => a.x0 - b.x0)
    for (let n = 1; n <= labels.length; n++) {
      const gap = gapOf(r, n)
      const taken: [number, number][][] = Array.from({ length: n }, () => [])
      const fits = sorted.every(l => {
        for (let k = 0; k < n; k++) {
          const fy = (l.drop + GAP_PAD + k * laneHeight[r] + l.size.height / 2) / (l.drop + gap)
          const cx = l.x0 + (l.x1 - l.x0) * widthAt(Math.min(1, Math.max(0, fy)))
          const [a, b] = [cx - l.size.width / 2, cx + l.size.width / 2]
          if (taken[k].every(([p, q]) => b + 6 <= p || a >= q + 6)) {
            taken[k].push([a, b])
            l.lane = k
            l.cx = cx
            return true
          }
        }
        return false
      })
      if (fits) return n
    }
    return 0
  })

  // Rank tops, each gap tall enough for its label lanes.
  const tops: number[] = []
  let y = MARGIN
  layers.forEach((_, r) => {
    tops[r] = y
    y += heightOf(r) + gapOf(r, laneCount[r])
  })

  const placedEdges: PlacedEdge[] = edges.map((e, i) => {
    const c = chains[i]
    const from = slots.get(c[0])!
    const to = slots.get(c[c.length - 1])!
    const points: [number, number][] = [[ends.get(`out:${i}>${c[1]}`)!, tops[from.rank] + from.height]]
    for (const id of c.slice(1, -1)) {
      const s = slots.get(id)!
      const x = s.x + s.width / 2
      points.push([x, tops[s.rank]], [x, tops[s.rank] + heightOf(s.rank)])
    }
    points.push([ends.get(`in:${i}>${c[c.length - 2]}`)!, tops[to.rank]])
    const l = gaps[from.rank].find(p => p.edge === i)
    const top = tops[from.rank] + heightOf(from.rank) + GAP_PAD + (l?.lane ?? 0) * laneHeight[from.rank]
    const label = l ? { x: l.cx - l.size.width / 2, y: top, ...l.size, lines: l.lines } : null
    return { ...e, d: curve(points), label }
  })

  const placedNodes = nodes.map(n => {
    const s = slots.get(n.id)!
    return { ...n, x: s.x, y: tops[s.rank], width: s.width, height: s.height }
  })
  const labels = placedEdges.flatMap(e => e.label ? [e.label] : [])
  const left = Math.min(0, ...labels.map(l => l.x - MARGIN))
  const right = Math.max(0, ...placedNodes.map(n => n.x + n.width), ...labels.map(l => l.x + l.width)) + MARGIN
  const bottom = Math.max(0, ...placedNodes.map(n => n.y + n.height)) + MARGIN
  return { nodes: placedNodes, edges: placedEdges, left, width: right - left, height: bottom }
}
