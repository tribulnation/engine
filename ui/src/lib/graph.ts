// The Requirements tab's two graphs (process types from their declarations, live tasks from their
// targets), their layered layout (dependents above what they require), and the canvas's view:
// fitting, zooming, keeping a node in sight and moving between nodes with the arrow keys.

import type { Process, ProcessDecl, RequireDecl, Task, TaskStatus } from './types'

/** A box of the graph: a process type or a task. */
export type GraphNode = {
  /** Process name or task key */
  id: string
  /** Task status: a live task's, or that of a required task that is down; `missing` for a target no task matches */
  status?: TaskStatus | 'missing'
}

/** A requirement: from the dependent to the process or task it requires. */
export type GraphEdge = {
  from: string
  to: string
  /** Requirement name, with `[]` for a `require_all` */
  name: string
  optional: boolean
  /** What the dependent does with it, a line per kind of use (`usesOf`) */
  uses?: string[]
}

/** What an edge is labelled with: its requirement's name, that and what the dependent uses of it, or nothing. */
export type LabelMode = 'names' | 'uses' | 'none'

export type Graph = { nodes: GraphNode[], edges: GraphEdge[] }

// ── declarations ─────────────────────────────────────────────────────────────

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

// ── graphs ───────────────────────────────────────────────────────────────────

function declEdge(decl: ProcessDecl, r: RequireDecl, from: string, to: string): GraphEdge {
  return { from, to, name: r.all ? `${r.name}[]` : r.name, optional: r.optional, uses: usesOf(decl, r) }
}

/** The process-type graph, from each process's declaration. */
export function typeGraph(procs: Process[]): Graph {
  return {
    nodes: procs.map(p => ({ id: p.name })),
    edges: procs.flatMap(p => p.declaration.requires.map(r => declEdge(p.declaration, r, p.name, r.process))),
  }
}

/**
 * The instance graph: live tasks, wired by their `targets`. A target that is not live is still a node: with its
 * status when it is one of `down` (the failed and stopped tasks the dashboard lists), else `missing`.
 */
export function instanceGraph(tasks: Task[], procs: Process[], down: Task[] = []): Graph {
  const byName = new Map(procs.map(p => [p.name, p]))
  const nodes: GraphNode[] = tasks.map(t => ({ id: t.key, status: t.status }))
  const seen = new Set(nodes.map(n => n.id))
  const edges: GraphEdge[] = []
  for (const t of tasks) {
    const decl = byName.get(t.process)?.declaration
    for (const target of t.targets ?? []) {
      const r = decl?.requires.find(r => r.name === target.requirement)
      edges.push(decl && r ? declEdge(decl, r, t.key, target.key) : { from: t.key, to: target.key, name: target.requirement, optional: false })
      if (!seen.has(target.key)) {
        nodes.push({ id: target.key, status: down.find(d => d.key === target.key)?.status ?? 'missing' })
        seen.add(target.key)
      }
    }
  }
  return { nodes, edges }
}

/** The part of a graph that requirements link, and the nodes on their own: they require nothing and nothing requires them. */
export function linked(graph: Graph): { graph: Graph, alone: GraphNode[] } {
  const ids = new Set(graph.nodes.map(n => n.id))
  const edges = graph.edges.filter(e => ids.has(e.from) && ids.has(e.to) && e.from !== e.to)
  const touched = new Set(edges.flatMap(e => [e.from, e.to]))
  return {
    graph: { nodes: graph.nodes.filter(n => touched.has(n.id)), edges },
    alone: graph.nodes.filter(n => !touched.has(n.id)).sort((a, b) => a.id.localeCompare(b.id)),
  }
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

export type Size = { width: number, height: number }

export type PlacedNode = GraphNode & { x: number, y: number, width: number, height: number }

export type PlacedLabel = { x: number, y: number, width: number, height: number, lines: string[] }

export type PlacedEdge = GraphEdge & {
  /** SVG path data */
  d: string
  /** SVG path data of the arrowhead at its end */
  head: string
  label: PlacedLabel | null
}

/** Coordinates may be negative where a label hangs out: draw with the viewBox `left top width height`. */
export type Layout = {
  nodes: PlacedNode[]
  edges: PlacedEdge[]
  left: number
  top: number
  width: number
  height: number
  /** Where reading starts: the middle node of the first rank, one that nothing drawn requires */
  first: string | null
}

const NOTHING: Layout = { nodes: [], edges: [], left: 0, top: 0, width: 0, height: 0, first: null }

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

/** A point of the layout as it is drawn: ranks run down the page, or across it. */
type Turn = (x: number, y: number) => [number, number]

function curve(points: [number, number][], turn: Turn): string {
  let d = `M${turn(...points[0])}`
  for (let i = 1; i < points.length; i++) {
    const [x0, y0] = points[i - 1]
    const [x1, y1] = points[i]
    const ym = (y0 + y1) / 2
    d += x0 === x1 ? ` L${turn(x1, y1)}` : ` C${turn(x0, ym)} ${turn(x1, ym)} ${turn(x1, y1)}`
  }
  return d
}

/** The arrowhead of an edge that ends at a point, coming from the rank before. */
function arrow([x, y]: [number, number], turn: Turn): string {
  return `M${turn(x - 4, y - 7)} L${turn(x, y)} L${turn(x + 4, y - 7)} z`
}

/**
 * Layered layout: rank by longest path, dummy slots for edges spanning ranks, two
 * barycenter passes for the order, then coordinates; labels sit in the gap under their
 * edge's source, stacked in lanes where they would overlap; `mode` says what they hold. A node without an edge sits in
 * the first rank: give it the `linked` part of a graph to leave those out.
 *
 * Ranks run down the page, dependents on top; with `across` they run left to right, which a
 * rank of many nodes fits far better (a node is wider than tall). The sideways layout is the
 * same one with every size turned on the way in and every point on the way out.
 */
export function layout(graph: Graph, sizeOf: (n: GraphNode) => Size, across = false, mode: LabelMode = 'names'): Layout {
  const turned = ({ width, height }: Size): Size => across ? { width: height, height: width } : { width, height }
  const turn: Turn = (x, y) => across ? [y, x] : [x, y]
  const size = (n: GraphNode) => turned(sizeOf(n))
  const nodes = [...graph.nodes].sort((a, b) => a.id.localeCompare(b.id))
  const byId = new Map(nodes.map(n => [n.id, n]))
  const edges = graph.edges.filter(e => byId.has(e.from) && byId.has(e.to) && e.from !== e.to)
  if (nodes.length === 0) return NOTHING

  const rank = ranks(nodes.map(n => n.id), edges)
  const depth = Math.max(...rank.values()) + 1
  const slots = new Map<string, Slot>()
  const layers: Slot[][] = Array.from({ length: depth }, () => [])
  const add = (s: Slot) => { slots.set(s.id, s); layers[s.rank].push(s) }
  for (const n of nodes) add({ id: n.id, rank: rank.get(n.id)!, ...size(n), x: 0, dummy: false })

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

  order(layers, up, down)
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
    if (mode === 'none') return
    const lines = [edges[i].name, ...(mode === 'uses' ? edges[i].uses ?? [] : [])]
    const from = slots.get(c[0])!
    const next = slots.get(c[1])!
    const x0 = ends.get(`out:${i}>${c[1]}`)!
    const x1 = c.length === 2 ? ends.get(`in:${i}>${c[0]}`)! : next.x + next.width / 2
    const drop = heightOf(from.rank) - from.height
    gaps[from.rank].push({ edge: i, x0, x1, drop, size: turned(labelSize(lines)), lines, lane: 0, cx: 0 })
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
    const label = l ? { ...box(l.cx - l.size.width / 2, top, l.size), lines: l.lines } : null
    return { ...e, d: curve(points, turn), head: arrow(points[points.length - 1], turn), label }
  })

  const placedNodes = nodes.map(n => {
    const s = slots.get(n.id)!
    return { ...n, ...box(s.x, tops[s.rank], s) }
  })
  const labels = placedEdges.flatMap(e => e.label ? [e.label] : [])
  const boxes = [...placedNodes, ...labels]
  const left = Math.min(0, ...boxes.map(b => b.x - MARGIN))
  const top = Math.min(0, ...boxes.map(b => b.y - MARGIN))
  const right = Math.max(0, ...boxes.map(b => b.x + b.width)) + MARGIN
  const bottom = Math.max(0, ...boxes.map(b => b.y + b.height)) + MARGIN
  const roots = layers[0].filter(s => !s.dummy)
  return { nodes: placedNodes, edges: placedEdges, left, top, width: right - left, height: bottom - top, first: roots[Math.floor((roots.length - 1) / 2)]?.id ?? null }

  /** A box of the layout as it is drawn. */
  function box(x: number, y: number, { width, height }: Size) {
    const [bx, by] = turn(x, y)
    return { x: bx, y: by, ...turned({ width, height }) }
  }
}

// ── node text ────────────────────────────────────────────────────────────────

/** Lines a monospace name takes in `width` pixels at a font size when it breaks at any character, so no name is ever cut. */
export function nameLines(name: string, width: number, font: number): number {
  const perLine = Math.max(1, Math.floor(width / (font * CHAR)))
  return Math.max(1, Math.ceil(name.length / perLine))
}

// ── the canvas's view ────────────────────────────────────────────────────────

/** Where the graph sits in its canvas: a layout point `p` is drawn at `(p - (left, top)) * k + (x, y)`. */
export type View = { x: number, y: number, k: number }

/** How far the view zooms in. */
export const ZOOM_MAX = 1.5
/** Space kept between the graph and the canvas's edges. */
const VIEW_PAD = 12

/**
 * The view that shows the whole graph, centred, at most at its drawn size and never under `floor`: along an axis
 * the graph is too large for at that zoom, the view is on the node reading starts at.
 */
export function fitView(layout: Layout, box: Size, floor = 0): View {
  if (!layout.width || !layout.height || !box.width || !box.height) return { x: 0, y: 0, k: 1 }
  const whole = Math.min(1, (box.width - 2 * VIEW_PAD) / layout.width, (box.height - 2 * VIEW_PAD) / layout.height)
  const k = Math.max(whole, floor, 0.05)
  const first = layout.nodes.find(n => n.id === layout.first) ?? layout.nodes[0]
  return clampView({
    k,
    x: box.width / 2 - (first.x - layout.left + first.width / 2) * k,
    y: box.height / 2 - (first.y - layout.top + first.height / 2) * k,
  }, layout, box)
}

/** The smallest zoom the canvas allows: the whole graph in view, or half size for a graph that fits larger. */
export function zoomMin(layout: Layout, box: Size): number {
  return Math.min(0.5, fitView(layout, box).k)
}

function clampAxis(at: number, size: number, room: number): number {
  if (size + 2 * VIEW_PAD <= room) return (room - size) / 2
  return Math.min(VIEW_PAD, Math.max(room - size - VIEW_PAD, at))
}

/** A view kept on the graph: centred along an axis it fits in, otherwise stopped at the graph's edges. */
export function clampView(view: View, layout: Layout, box: Size): View {
  return {
    k: view.k,
    x: clampAxis(view.x, layout.width * view.k, box.width),
    y: clampAxis(view.y, layout.height * view.k, box.height),
  }
}

/** The view zoomed to `k` with the canvas point `at` staying where it is. */
export function zoomAt(view: View, k: number, at: { x: number, y: number }, layout: Layout, box: Size): View {
  const next = Math.min(ZOOM_MAX, Math.max(zoomMin(layout, box), k))
  const f = next / view.k
  return clampView({ k: next, x: at.x - (at.x - view.x) * f, y: at.y - (at.y - view.y) * f }, layout, box)
}

/** Whether the view can still move by `(dx, dy)`: false at the graph's edge, so the page scrolls instead. */
export function canPan(view: View, dx: number, dy: number, layout: Layout, box: Size): boolean {
  const next = clampView({ ...view, x: view.x + dx, y: view.y + dy }, layout, box)
  return Math.abs(next.x - view.x) > 0.5 || Math.abs(next.y - view.y) > 0.5
}

/** The view moved as little as it takes to show a node whole; unchanged when the node is already in sight. */
export function reveal(view: View, node: PlacedNode, layout: Layout, box: Size): View {
  const shift = (start: number, size: number, room: number) => {
    const [lo, hi] = [VIEW_PAD, room - VIEW_PAD]
    if (start < lo || size > hi - lo) return lo - start
    return start + size > hi ? hi - (start + size) : 0
  }
  const dx = shift((node.x - layout.left) * view.k + view.x, node.width * view.k, box.width)
  const dy = shift((node.y - layout.top) * view.k + view.y, node.height * view.k, box.height)
  return dx || dy ? { k: view.k, x: view.x + dx, y: view.y + dy } : view
}

/** The view after the layout changed under it: `anchor`, a node of both layouts, stays where it was on the canvas. */
export function follow(view: View, before: Layout, after: Layout, anchor: string, box: Size): View {
  const a = before.nodes.find(n => n.id === anchor)
  const b = after.nodes.find(n => n.id === anchor)
  if (!a || !b) return clampView(view, after, box)
  return clampView({
    k: view.k,
    x: view.x + ((a.x - before.left) - (b.x - after.left)) * view.k,
    y: view.y + ((a.y - before.top) - (b.y - after.top)) * view.k,
  }, after, box)
}

/** The node nearest the middle of the canvas: what the eye is on when nothing is selected. */
export function centreNode(view: View, layout: Layout, box: Size): string | null {
  const [cx, cy] = [(box.width / 2 - view.x) / view.k + layout.left, (box.height / 2 - view.y) / view.k + layout.top]
  let best: string | null = null
  let least = Infinity
  for (const n of layout.nodes) {
    const d = Math.hypot(n.x + n.width / 2 - cx, n.y + n.height / 2 - cy)
    if (d < least) [best, least] = [n.id, d]
  }
  return best
}

export type ArrowKey = 'ArrowUp' | 'ArrowDown' | 'ArrowLeft' | 'ArrowRight'

/** The node an arrow key leads to from `id`: the nearest one that way, a step off the key's axis counting double; null at the edge. */
export function step(layout: Layout, id: string, key: ArrowKey): string | null {
  const from = layout.nodes.find(n => n.id === id)
  if (!from) return layout.nodes[0]?.id ?? null
  const centre = (n: PlacedNode): [number, number] => [n.x + n.width / 2, n.y + n.height / 2]
  const [fx, fy] = centre(from)
  const vertical = key === 'ArrowUp' || key === 'ArrowDown'
  const sign = key === 'ArrowUp' || key === 'ArrowLeft' ? -1 : 1
  let best: string | null = null
  let least = Infinity
  for (const n of layout.nodes) {
    if (n.id === id) continue
    const [x, y] = centre(n)
    const along = (vertical ? y - fy : x - fx) * sign
    const across = Math.abs(vertical ? x - fx : y - fy)
    if (along < 1) continue
    const d = along + 2 * across
    if (d < least) [best, least] = [n.id, d]
  }
  return best
}
