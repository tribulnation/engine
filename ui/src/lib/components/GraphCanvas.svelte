<!-- A laid-out graph on a canvas the user moves: nodes as boxes (the page writes what is in them, in the slot), requirement
     edges with their names, and above it a strip with the zoom buttons, so nothing lies over the graph. Drag or scroll
     to pan, pinch or Ctrl-scroll to zoom, the buttons to zoom and fit. A node opens its page; with the keyboard the
     arrows move between nodes, Enter opens the one in focus, + and − zoom and 0 fits.

     The view never moves by itself while the user reads: a graph that changes under it keeps the node in the middle
     where it was, unless the whole graph is still fitted. A view change the user asked for with a button or a key
     eases there (the `--t-move` of every row that changes place); dragging and scrolling follow the hand. -->
<script lang="ts">
  import { onMount } from 'svelte'
  import { cubicOut } from 'svelte/easing'
  import { tweened } from 'svelte/motion'
  import { ZOOM_MAX, canPan, centreNode, clampView, fitView, follow, reveal, step, zoomAt, zoomMin } from '$lib/graph'
  import type { ArrowKey, Layout, PlacedNode, Size, View } from '$lib/graph'
  import { T, phone, reducedMotion } from '$lib/ui/motion'

  export let layout: Layout
  /** What the graph shows, for screen readers: "Requirements between live tasks" */
  export let label: string
  /** The page a node opens; null for a node without one */
  export let href: (n: PlacedNode) => string | null = () => null
  /** A node's name for screen readers: what it is and its state */
  export let name: (n: PlacedNode) => string = n => n.id

  /** A graph that would be under 60% of its size when fitted is too small to make out: it opens at 75%, from its first rank. */
  const [SMALL, READABLE] = [0.6, 0.75]
  /** Pixels a pointer moves before a press is a drag and not a click. */
  const SLOP = 5

  let box: HTMLDivElement
  let size: Size | null = null
  /** Where the view is going; `view` is what is drawn, and eases there after a button or a key */
  let target: View = { x: 0, y: 0, k: 1 }
  const view = tweened<View>(target, { duration: 0, easing: cubicOut })
  /** The whole graph is in view as the canvas put it there, so it is fitted again when the graph or the canvas changes */
  let fitted = true
  /** The layout the view was last set for */
  let seen: Layout | null = null
  /** The node under the pointer or in keyboard focus: its edges are picked out */
  let lit: string | null = null
  /** The press in progress: its pointers, whether it became a drag, and the pinch's last span */
  const pointers = new Map<number, { x: number, y: number }>()
  let dragging = false
  let span = 0
  /** A drag just ended: the click that follows it is not a click */
  let dragged = false

  $: room = size
  $: near = new Set(layout.edges.flatMap(e => e.from === lit || e.to === lit ? [e.from, e.to] : []))
  /** The one node Tab stops at: the first in reading order */
  $: stop = [...layout.nodes].sort((a, b) => a.y - b.y || a.x - b.x)[0]?.id ?? null
  $: layout, room, sync()

  function go(to: View, ease = false) {
    target = to
    void view.set(to, { duration: ease && !reducedMotion() ? T.move : 0 })
  }

  /** The view a graph opens in, and stays in until the user moves it. */
  function opening(box: Size): View {
    // On a phone a node is a target for a thumb: full size, and the canvas moves under the finger.
    if (phone()) return fitView(layout, box, 1)
    const whole = fitView(layout, box)
    return whole.k >= SMALL ? whole : fitView(layout, box, READABLE)
  }

  /** Put the view right after the graph or the canvas changed. */
  function sync() {
    if (!room) return
    const first = seen === null
    if (first || fitted) {
      go(opening(room), !first && seen === layout)
    } else if (seen !== layout) {
      go(follow(target, seen!, layout, centreNode(target, seen!, room) ?? '', room))
    } else {
      go(clampView(target, layout, room), true)
    }
    seen = layout
  }

  function show(node: PlacedNode, ease: boolean) {
    if (!room) return
    const to = reveal(target, node, layout, room)
    if (to === target) return
    fitted = false
    go(to, ease)
  }

  function fit() {
    if (!room) return
    fitted = true
    go(fitView(layout, room), true)
  }

  function zoom(k: number, at?: { x: number, y: number }, ease = false) {
    if (!room) return
    fitted = false
    go(zoomAt(target, k, at ?? { x: room.width / 2, y: room.height / 2 }, layout, room), ease)
  }

  function local(e: { clientX: number, clientY: number }): { x: number, y: number } {
    const r = box.getBoundingClientRect()
    return { x: e.clientX - r.left, y: e.clientY - r.top }
  }

  function onWheel(e: WheelEvent) {
    if (!room) return
    const unit = e.deltaMode === 1 ? 16 : 1
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault()
      zoom(target.k * Math.exp(-e.deltaY * unit * 0.0015), local(e))
      return
    }
    const [dx, dy] = [-e.deltaX * unit, -e.deltaY * unit]
    // At the graph's edge the wheel is the page's again.
    if (!canPan(target, dx, dy, layout, room)) return
    e.preventDefault()
    fitted = false
    go(clampView({ ...target, x: target.x + dx, y: target.y + dy }, layout, room))
  }

  function onDown(e: PointerEvent) {
    if (e.pointerType === 'mouse' && e.button !== 0) return
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY })
    if (pointers.size === 1) dragging = false
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()]
      span = Math.hypot(a.x - b.x, a.y - b.y)
      grab()
    }
  }

  function grab() {
    dragging = true
    for (const id of pointers.keys()) box.setPointerCapture(id)
  }

  function onMove(e: PointerEvent) {
    const p = pointers.get(e.pointerId)
    if (!p || !room) return
    const [dx, dy] = [e.clientX - p.x, e.clientY - p.y]
    if (pointers.size === 1) {
      if (!dragging && Math.hypot(dx, dy) < SLOP) return
      if (!dragging) grab()
      Object.assign(p, { x: e.clientX, y: e.clientY })
      fitted = false
      go(clampView({ ...target, x: target.x + dx, y: target.y + dy }, layout, room))
    } else if (pointers.size === 2) {
      Object.assign(p, { x: e.clientX, y: e.clientY })
      const [a, b] = [...pointers.values()]
      const next = Math.hypot(a.x - b.x, a.y - b.y)
      // Two fingers: the point between them stays under them while they spread or close, and moves with them.
      const mid = local({ clientX: (a.x + b.x) / 2, clientY: (a.y + b.y) / 2 })
      zoom(target.k * (span ? next / span : 1), mid)
      go(clampView({ ...target, x: target.x + dx / 2, y: target.y + dy / 2 }, layout, room))
      span = next
    }
  }

  function onUp(e: PointerEvent) {
    if (!pointers.delete(e.pointerId) || pointers.size) return
    if (dragging) {
      dragged = true
      setTimeout(() => { dragged = false })
    }
    dragging = false
  }

  /** A node opens its page, unless the press that ends on it was a drag. */
  function clicked(e: MouseEvent) {
    if (dragged) e.preventDefault()
  }

  const entered = (n: PlacedNode) => (e: PointerEvent) => {
    if (e.pointerType === 'mouse') lit = n.id
  }

  function focusNode(id: string) {
    box.querySelector<HTMLElement>(`[data-node="${CSS.escape(id)}"]`)?.focus({ preventScroll: true })
  }

  function onKey(e: KeyboardEvent) {
    if (e.ctrlKey || e.metaKey || e.altKey) return
    const on = e.target instanceof HTMLElement ? e.target.closest<HTMLElement>('.node')?.dataset.node ?? null : null
    if (e.key.startsWith('Arrow') && on !== null) {
      const to = step(layout, on, e.key as ArrowKey)
      e.preventDefault()
      if (to) focusNode(to)
    } else if (e.key === '+' || e.key === '=') {
      zoom(target.k * 1.25, undefined, true)
    } else if (e.key === '-') {
      zoom(target.k / 1.25, undefined, true)
    } else if (e.key === '0') {
      fit()
    }
  }

  /** A node that takes the keyboard's focus is lit like one under the pointer, and brought into sight. */
  const focused = (n: PlacedNode) => (e: FocusEvent) => {
    lit = n.id
    if (e.target instanceof HTMLElement && e.target.matches(':focus-visible')) show(n, true)
  }

  onMount(() => {
    const seenSize = new ResizeObserver(() => { size = { width: box.clientWidth, height: box.clientHeight } })
    seenSize.observe(box)
    return () => seenSize.disconnect()
  })
</script>

<div class="graph">
  <div class="bar">
    <div class="zoom">
      <button class="btn ghost icon" type="button" aria-label="Zoom out" title="Zoom out (−)" disabled={!room || target.k <= zoomMin(layout, room) + 0.001} on:click={() => zoom(target.k / 1.25, undefined, true)}>−</button>
      <button class="btn ghost pct" type="button" aria-label="Zoom {Math.round(target.k * 100)} percent: show at full size" title="Full size" on:click={() => zoom(1, undefined, true)}>{Math.round(target.k * 100)}<span class="number-unit">%</span></button>
      <button class="btn ghost icon" type="button" aria-label="Zoom in" title="Zoom in (+)" disabled={target.k >= ZOOM_MAX - 0.001} on:click={() => zoom(target.k * 1.25, undefined, true)}>+</button>
      <button class="btn ghost fit" type="button" title="Fit the whole graph (0)" on:click={fit}>Fit</button>
    </div>
  </div>
  <!-- svelte-ignore a11y-no-noninteractive-element-interactions -->
  <div
    class="canvas" class:dragging bind:this={box} role="group" aria-label={label}
    on:wheel|nonpassive={onWheel} on:pointerdown={onDown} on:pointermove={onMove} on:pointerup={onUp} on:pointercancel={onUp}
    on:keydown={onKey}
    on:scroll={() => { box.scrollLeft = 0; box.scrollTop = 0 }}
  >
    {#if size}
      <div class="world" style:transform="translate({$view.x}px, {$view.y}px) scale({$view.k})" style:width="{layout.width}px" style:height="{layout.height}px">
        <svg class="edges" width={layout.width} height={layout.height} viewBox="{layout.left} {layout.top} {layout.width} {layout.height}" aria-hidden="true">
          {#each layout.edges as e, i (i)}
            {@const on = lit !== null && (e.from === lit || e.to === lit)}
            <g class="edge" class:on class:dim={lit !== null && !on}>
              <path class="line" class:dashed={e.optional} d={e.d} />
              <path class="head" d={e.head} />
              {#if e.label}
                <rect x={e.label.x} y={e.label.y} width={e.label.width} height={e.label.height} rx="2" />
                {#each e.label.lines as line, j}
                  <text x={e.label.x + 4} y={e.label.y + 12 + j * 13} class:first={j === 0}>{line}</text>
                {/each}
              {/if}
            </g>
          {/each}
        </svg>
        {#each layout.nodes as n (n.id)}
          {@const to = href(n)}
          <svelte:element
            this={to ? 'a' : 'div'}
            class="node {n.status ?? ''}" class:dim={lit !== null && n.id !== lit && !near.has(n.id)}
            href={to} role={to ? undefined : 'img'} draggable="false"
            tabindex={n.id === stop ? 0 : -1} data-node={n.id}
            aria-label={name(n)}
            style:left="{n.x - layout.left}px" style:top="{n.y - layout.top}px" style:width="{n.width}px" style:height="{n.height}px"
            on:click={clicked}
            on:pointerenter={entered(n)}
            on:pointerleave={() => { lit = null }}
            on:focus={focused(n)}
            on:blur={() => { lit = null }}
          >
            <slot node={n} />
          </svelte:element>
        {/each}
      </div>
    {/if}
  </div>
</div>

<style>
  .graph { height: 100%; display: flex; flex-direction: column; border: 1px solid var(--border); border-radius: var(--radius); }
  .bar { flex: none; display: flex; border-bottom: 1px solid var(--border); }
  .canvas {
    position: relative; flex: 1; min-height: 0; overflow: hidden; touch-action: none; user-select: none; cursor: grab;
    background-image: radial-gradient(var(--border) 1px, transparent 1px); background-size: 20px 20px; background-position: 10px 10px;
  }
  .canvas.dragging { cursor: grabbing; }
  .world { position: absolute; left: 0; top: 0; transform-origin: 0 0; }
  .edges { position: absolute; left: 0; top: 0; overflow: visible; pointer-events: none; }

  .line { fill: none; stroke: var(--border-2); stroke-width: 1.25; }
  .line.dashed { stroke-dasharray: 5 4; }
  .head { fill: var(--border-2); }
  .edge rect { fill: var(--bg); stroke: var(--border); }
  .edge text { font-family: var(--font-data); font-size: 10.5px; fill: var(--muted-2); }
  .edge text.first { fill: var(--muted); font-weight: 600; }
  .edge.on .line { stroke: var(--text-soft); stroke-width: 1.5; }
  .edge.on .head { fill: var(--text-soft); }
  .edge.on rect { stroke: var(--border-2); }
  .edge.on text { fill: var(--text-soft); }
  .edge.on text.first { fill: var(--text); }
  .edge, .node { transition: opacity var(--t-fast); }
  .dim { opacity: 0.3; }

  .node {
    position: absolute; display: block; box-sizing: border-box; -webkit-tap-highlight-color: transparent;
    background: var(--surface); border: 1px solid var(--border-2); border-radius: var(--radius);
    transition: opacity var(--t-fast), background-color var(--t-fast), border-color var(--t-fast);
  }
  a.node:hover { background: var(--surface-2); }
  .node:focus-visible { outline-offset: 2px; }
  .node.missing { background: var(--bg); border-style: dashed; }
  .node.error { border-color: color-mix(in srgb, var(--red) 55%, transparent); }
  .canvas.dragging .node { cursor: grabbing; }

  .zoom { flex: none; display: flex; margin-left: auto; border-left: 1px solid var(--border); }
  .zoom .btn { height: 30px; border: 0; border-radius: 0; font-family: var(--font-data); font-size: 12px; }
  .zoom .icon { width: 28px; font-size: 15px; }
  .zoom .pct { width: 52px; padding: 0; color: var(--text-soft); font-variant-numeric: tabular-nums; }
  .zoom .pct .number-unit { font-size: 11px; margin-left: 1px; }
  .zoom .fit { padding: 0 12px; border-left: 1px solid var(--border); font-family: var(--font-body); }
  @media (max-width: 768px) {
    .zoom { border-left: 0; }
    .zoom .btn { height: 40px; }
    .zoom .icon { width: 40px; }
    .zoom .fit { padding: 0 14px; }
  }
</style>
