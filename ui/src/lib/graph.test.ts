import { describe, expect, it } from 'vitest'
import {
  canPan, centreNode, clampView, fitView, follow, instanceGraph, layout, linked, nameLines, reveal, step,
  typeGraph, zoomAt, zoomMin, ZOOM_MAX,
} from './graph'
import type { Graph, GraphNode, Size } from './graph'
import { fixtureTasks } from './graph.fixture'
import fixture from './graph.fixture.json'
import type { Process, ProcessGraph, Task } from './types'

const DECLS = (fixture as unknown as ProcessGraph).processes

// The `?mock=1` fixture: an allocator that requires books, orders, venues and accounts, three strategies on top of it.
const procs = DECLS.map((declaration): Process => ({
  name: declaration.name, description: declaration.doc, schema: {}, restart: declaration.restart,
  class_name: declaration.type, module: 'procs', requirements: [], states: [], streams: [], rpcs: [], declaration,
}))
const tasks = instanceGraph(fixtureTasks, procs)
const size = (): Size => ({ width: 180, height: 60 })

const node = (id: string): GraphNode => ({ id })
const edge = (from: string, to: string, optional = false) => ({ from, to, name: 'r', optional })
/** quote requires mid, watcher requires quote optionally; lone requires nothing. */
const chain: Graph = { nodes: ['quote', 'mid', 'watcher', 'lone'].map(node), edges: [edge('quote', 'mid'), edge('watcher', 'quote', true)] }

describe('the graphs', () => {
  it('draws one node per process and one edge per requirement', () => {
    const g = typeGraph(procs)
    expect(g.nodes.map(n => n.id).sort()).toEqual(procs.map(p => p.name).sort())
    expect(g.edges.filter(e => e.from === 'allocator').map(e => e.to).sort()).toEqual(['account', 'depth-listener', 'orders', 'venue-status'])
    expect(g.edges.find(e => e.from === 'allocator' && e.to === 'orders')?.name).toBe('orders[]')
  })

  it('wires live tasks by their targets, and keeps a target that is not live as a node', () => {
    expect(tasks.edges.filter(e => e.from === 'market-maker/btc-a').map(e => e.to).sort()).toEqual(['allocator/btc', 'orders/sim_a:perp:BTC'])
    expect(tasks.nodes.find(n => n.id === 'venue-status/sim_c')?.status).toBe('missing')
  })

  it('gives a target that failed its status, so the node can open its page', () => {
    const failed = { key: 'venue-status/sim_c', status: 'error' } as Task
    expect(instanceGraph(fixtureTasks, procs, [failed]).nodes.find(n => n.id === 'venue-status/sim_c')?.status).toBe('error')
  })

  it('splits what requirements link from what is on its own', () => {
    const { graph, alone } = linked(chain)
    expect(graph.nodes.map(n => n.id)).toEqual(['quote', 'mid', 'watcher'])
    expect(alone.map(n => n.id)).toEqual(['lone'])
    expect(linked(tasks).alone.map(n => n.id)).toEqual(['spread-watch/sim_c:perp:BTC'])
  })
})

describe('layout', () => {
  const down = layout(linked(tasks).graph, size)
  const side = layout(linked(tasks).graph, size, true)
  const at = (l: typeof down, id: string) => l.nodes.find(n => n.id === id)!

  it('puts a dependent above what it requires, or left of it when the ranks run across', () => {
    for (const e of down.edges) expect(at(down, e.from).y + at(down, e.from).height).toBeLessThan(at(down, e.to).y)
    for (const e of side.edges) expect(at(side, e.from).x + at(side, e.from).width).toBeLessThan(at(side, e.to).x)
  })

  it('keeps every node its size and apart from the others, both ways', () => {
    for (const l of [down, side]) {
      for (const a of l.nodes) {
        expect([a.width, a.height]).toEqual([180, 60])
        for (const b of l.nodes) {
          if (a.id >= b.id) continue
          const apart = a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y
          expect(apart, `${a.id} over ${b.id}`).toBe(true)
        }
      }
    }
  })

  it('holds every node and label inside its bounds', () => {
    for (const l of [down, side]) {
      const boxes = [...l.nodes, ...l.edges.flatMap(e => e.label ? [e.label] : [])]
      for (const b of boxes) {
        expect(b.x).toBeGreaterThanOrEqual(l.left)
        expect(b.y).toBeGreaterThanOrEqual(l.top)
        expect(b.x + b.width).toBeLessThanOrEqual(l.left + l.width)
        expect(b.y + b.height).toBeLessThanOrEqual(l.top + l.height)
      }
    }
  })

  it('is far narrower across than down for a rank of many nodes', () => {
    expect(side.width).toBeLessThan(down.width / 1.5)
  })

  it('ends each edge in an arrowhead at the node it requires', () => {
    const e = down.edges[0]
    const [x, y] = e.d.slice(e.d.lastIndexOf(' ') + 1).split(',').map(Number)
    expect(y).toBe(at(down, e.to).y)
    expect(e.head).toContain(`L${x},${y}`)
  })

  it('labels each edge with the name of its requirement', () => {
    expect(down.edges.every(e => e.label?.lines.length === 1)).toBe(true)
    const reads: Graph = { nodes: [node('quote'), node('mid')], edges: [{ ...edge('quote', 'mid'), name: 'source' }] }
    expect(layout(reads, size).edges[0].label?.lines).toEqual(['source'])
  })

  it('lays out nothing as nothing', () => {
    expect(layout({ nodes: [], edges: [] }, size)).toEqual({ nodes: [], edges: [], left: 0, top: 0, width: 0, height: 0, first: null })
  })
})

describe('a name in a node', () => {
  it('takes as many lines as its characters need, never fewer than one', () => {
    expect(nameLines('btc', 141, 12.5)).toBe(1)
    expect(nameLines('a-very-long-task-id-for-the-doge-usd-perpetual-on-the-second-simulated-account-2026q4', 141, 12.5)).toBe(5)
    expect(nameLines('', 141, 12.5)).toBe(1)
  })
})

describe('the view', () => {
  const l = layout(linked(chain).graph, size)
  const wide = layout(linked(tasks).graph, size)
  const box = { width: 800, height: 500 }
  const phone = { width: 343, height: 420 }

  it('fits a small graph at its drawn size, centred', () => {
    const v = fitView(l, box)
    expect(v.k).toBe(1)
    expect(v.x).toBeCloseTo((box.width - l.width) / 2)
    expect(v.y).toBeCloseTo((box.height - l.height) / 2)
  })

  it('fits a large graph whole, and with a floor is on the node reading starts at instead', () => {
    const whole = fitView(wide, phone)
    expect(whole.k).toBeLessThan(0.3)
    expect(wide.width * whole.k).toBeLessThanOrEqual(phone.width)
    const readable = fitView(wide, phone, 0.75)
    const first = wide.nodes.find(n => n.id === wide.first)!
    expect(wide.edges.some(e => e.to === first.id)).toBe(false)
    expect(readable.k).toBe(0.75)
    expect((first.x - wide.left + first.width / 2) * 0.75 + readable.x).toBeCloseTo(phone.width / 2)
    expect(first.y * 0.75 + readable.y).toBeGreaterThanOrEqual(12)
  })

  it('zooms about a point, within its limits', () => {
    const v = fitView(wide, box)
    const at = { x: 400, y: 250 }
    const z = zoomAt(v, v.k * 2, at, wide, box)
    expect((at.x - z.x) / z.k).toBeCloseTo((at.x - v.x) / v.k)
    expect(zoomAt(v, 99, at, wide, box).k).toBe(ZOOM_MAX)
    expect(zoomAt(v, 0.001, at, wide, box).k).toBe(zoomMin(wide, box))
    expect(zoomMin(l, box)).toBe(0.5)
  })

  it('cannot be dragged off the graph, and centres a graph that fits', () => {
    expect(clampView({ x: 5000, y: -5000, k: 1 }, wide, phone)).toEqual({ k: 1, x: 12, y: phone.height - wide.height - 12 })
    expect(clampView({ x: 300, y: 300, k: 1 }, l, box)).toEqual(fitView(l, box))
  })

  it('knows when there is nothing left to pan, so the wheel goes back to the page', () => {
    const v = clampView({ x: 12, y: 12, k: 1 }, wide, phone)
    expect(canPan(v, -50, 0, wide, phone)).toBe(true)
    expect(canPan(v, 50, 0, wide, phone)).toBe(false)
    expect(canPan(fitView(l, box), 0, 50, l, box)).toBe(false)
  })

  it('brings a node into sight with the smallest move, and leaves a visible one alone', () => {
    const v = clampView({ x: 12, y: 12, k: 1 }, wide, phone)
    const far = [...wide.nodes].sort((a, b) => b.x - a.x)[0]
    const shown = reveal(v, far, wide, phone)
    expect((far.x - wide.left) + far.width + shown.x).toBeCloseTo(phone.width - 12)
    expect(reveal(shown, far, wide, phone)).toBe(shown)
  })

  it('keeps a node where it was when the layout changes under the view', () => {
    const before = layout(linked(tasks).graph, size)
    const after = layout(linked(tasks).graph, () => ({ width: 180, height: 110 }))
    const small = { width: 300, height: 120 }
    const v = { x: -400, y: -100, k: 1 }
    const id = 'allocator/btc'
    const [a, b] = [before.nodes.find(n => n.id === id)!, after.nodes.find(n => n.id === id)!]
    expect(b.y).not.toBe(a.y)
    const next = follow(v, before, after, id, small)
    expect((b.x - after.left) + next.x).toBeCloseTo((a.x - before.left) + v.x)
    expect((b.y - after.top) + next.y).toBeCloseTo((a.y - before.top) + v.y)
  })

  it('names the node in the middle of the canvas', () => {
    const n = wide.nodes[3]
    const v = { k: 1, x: phone.width / 2 - (n.x - wide.left + n.width / 2), y: phone.height / 2 - (n.y - wide.top + n.height / 2) }
    expect(centreNode(v, wide, phone)).toBe(n.id)
  })
})

describe('arrow keys', () => {
  const l = layout(linked(tasks).graph, size)

  it('go down to what a task requires and back up', () => {
    const down = step(l, 'market-maker/btc-a', 'ArrowDown')!
    expect(l.nodes.find(n => n.id === down)!.y).toBeGreaterThan(l.nodes.find(n => n.id === 'market-maker/btc-a')!.y)
    expect(step(l, 'allocator/btc', 'ArrowUp')).toMatch(/^(market-maker|grid|twap)\//)
  })

  it('go along a rank, and stop where the graph ends', () => {
    const row = l.nodes.filter(n => n.y === l.nodes.find(x => x.id === 'grid/btc')!.y).sort((a, b) => a.x - b.x)
    expect(step(l, row[0].id, 'ArrowRight')).toBe(row[1].id)
    expect(step(l, row[1].id, 'ArrowLeft')).toBe(row[0].id)
    expect(step(l, row[0].id, 'ArrowUp')).toBeNull()
    const leftmost = [...l.nodes].sort((a, b) => a.x - b.x)[0]
    expect(step(l, leftmost.id, 'ArrowLeft')).toBeNull()
  })

  it('reach every node from the first', () => {
    const seen = new Set<string>([l.nodes[0].id])
    const queue = [l.nodes[0].id]
    while (queue.length) {
      const id = queue.shift()!
      for (const key of ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'] as const) {
        const to = step(l, id, key)
        if (to && !seen.has(to)) { seen.add(to); queue.push(to) }
      }
    }
    expect(seen.size).toBe(l.nodes.length)
  })
})
