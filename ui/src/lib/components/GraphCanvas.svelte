<!-- A laid-out graph as SVG: boxes with rows, requirement edges with labels, zoom and selection. -->
<script lang="ts" context="module">
  let instances = 0
</script>

<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import type { Layout, PlacedNode } from '$lib/graph'
  import { trunc } from '$lib/utils'

  export let layout: Layout
  /** Highlighted node id */
  export let selected: string | null = null
  /** `[name, value]` pairs a node shows under its title; a pair with an empty name is a plain line */
  export let rows: (n: PlacedNode) => [string, string][] = () => []
  /** Whether clicking a node selects it */
  export let selectable: (n: PlacedNode) => boolean = () => true
  /** Whether a node draws a menu button (the sim's kill menu) */
  export let menu: (n: PlacedNode) => boolean = () => false

  const dispatch = createEventDispatcher<{ select: string, menu: { id: string, x: number, y: number } }>()
  const marker = `graph-arrow-${++instances}`
  /** Monospace advance per pixel of font size, as in `graph.ts`. */
  const CHAR = 0.6

  let hovered: string | null = null
  let zoom = 1
  let box: HTMLDivElement

  $: focus = hovered ?? selected
  $: incident = new Set(layout.edges.flatMap(e => e.from === focus || e.to === focus ? [e.from, e.to] : []))

  /** Characters of a font size that fit a width. */
  function fit(width: number, size: number): number {
    return Math.max(4, Math.floor(width / (size * CHAR)))
  }

  function setZoom(z: number) {
    zoom = Math.min(2, Math.max(0.3, Math.round(z * 100) / 100))
  }

  function fitWidth() {
    if (box) setZoom(Math.min(1, (box.clientWidth - 16) / layout.width))
  }

  function pick(n: PlacedNode) {
    if (selectable(n)) dispatch('select', n.id)
  }

  /** Open a node's menu at the pointer, or under the button when opened from the keyboard. */
  function openMenu(ev: MouseEvent | KeyboardEvent, n: PlacedNode) {
    ev.stopPropagation()
    ev.preventDefault()
    const r = (ev.currentTarget as Element).getBoundingClientRect()
    const at = ev instanceof MouseEvent && ev.detail > 0 ? { x: ev.clientX, y: ev.clientY } : { x: r.left, y: r.bottom + 4 }
    dispatch('menu', { id: n.id, ...at })
  }
</script>

<div class="wrap">
  <div class="zoom">
    <button class="btn small ghost" on:click={() => setZoom(zoom - 0.1)} aria-label="Zoom out" title="Zoom out">−</button>
    <button class="btn small ghost mono" on:click={() => setZoom(1)} title="Actual size">{Math.round(zoom * 100)}%</button>
    <button class="btn small ghost" on:click={() => setZoom(zoom + 0.1)} aria-label="Zoom in" title="Zoom in">+</button>
    <button class="btn small ghost" on:click={fitWidth} title="Fit the width">Fit</button>
  </div>
  <div class="canvas" bind:this={box}>
  <svg
    width={layout.width * zoom}
    height={layout.height * zoom}
    viewBox="{layout.left} 0 {layout.width} {layout.height}"
    role="img"
    aria-label="Requirement graph"
  >
    <defs>
      <marker id={marker} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path class="arrow" d="M0,0 L8,4 L0,8 z" />
      </marker>
      <marker id="{marker}-on" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path class="arrow on" d="M0,0 L8,4 L0,8 z" />
      </marker>
    </defs>

    {#each layout.edges as e, i (i)}
      {@const on = focus !== null && (e.from === focus || e.to === focus)}
      <g class="edge" class:on class:dim={focus !== null && !on}>
        <title>{e.title}</title>
        <path class="line" class:dashed={e.optional} d={e.d} marker-end="url(#{on ? `${marker}-on` : marker})" />
      </g>
    {/each}

    {#each layout.edges as e, i (i)}
      {#if e.label}
        {@const on = focus !== null && (e.from === focus || e.to === focus)}
        <g class="edge-label" class:on class:dim={focus !== null && !on}>
          <title>{e.title}</title>
          <rect x={e.label.x} y={e.label.y} width={e.label.width} height={e.label.height} rx="3" />
          {#each e.label.lines as line, j}
            <text x={e.label.x + 4} y={e.label.y + 12 + j * 13} class:head={j === 0}>{line}</text>
          {/each}
        </g>
      {/if}
    {/each}

    {#each layout.nodes as n (n.id)}
      {@const lines = rows(n)}
      {@const status = n.status === 'missing' ? 'stopped' : n.status}
      {@const kebab = menu(n)}
      <!-- svelte-ignore a11y-no-noninteractive-tabindex -->
      <g
        class="node {status ? `st-${status}` : ''}"
        class:missing={n.status === 'missing'}
        class:sel={n.id === selected}
        class:dim={focus !== null && n.id !== focus && !incident.has(n.id)}
        class:pickable={selectable(n)}
        role={selectable(n) ? 'button' : 'group'}
        tabindex={selectable(n) ? 0 : -1}
        aria-label={n.id}
        transform="translate({n.x},{n.y})"
        on:click={() => pick(n)}
        on:keydown={ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); pick(n) } }}
        on:mouseenter={() => { hovered = n.id }}
        on:mouseleave={() => { hovered = null }}
      >
        <title>{n.status === 'missing' ? `${n.id}: no live task` : n.status ? `${n.id}: ${n.status}` : n.id}</title>
        <rect class="box" width={n.width} height={n.height} rx="7" />
        {#if n.status}
          <rect class="bar" width="3" height={n.height - 12} x="0" y="6" rx="1.5" />
          <circle class="dot" cx={n.width - 14} cy="15" r="4" />
        {/if}
        {#if kebab}
          <g
            class="kebab"
            role="button"
            tabindex="0"
            aria-label="Kill {n.id}…"
            transform="translate({n.width - 34},7)"
            on:click={ev => openMenu(ev, n)}
            on:keydown={ev => { if (ev.key === 'Enter' || ev.key === ' ') openMenu(ev, n) }}
          >
            <title>Kill…</title>
            <rect width="14" height="16" rx="3" />
            <circle cx="7" cy="3.5" r="1.4" /><circle cx="7" cy="8" r="1.4" /><circle cx="7" cy="12.5" r="1.4" />
          </g>
        {/if}
        <text class="title" x="12" y="20">{trunc(n.title, fit(n.width - (kebab ? 50 : 36), 12) - 1)}</text>
        <text class="sub" x="12" y="35">{trunc(n.status === 'missing' ? `${n.subtitle} · not running` : n.subtitle, fit(n.width - 24, 10.5) - 1)}</text>
        {#each lines as [name, value], j}
          {@const y = 54 + j * 16}
          {#if name}
            <text class="row-name" x="12" y={y}>{name}</text>
            <text class="row-value" x={n.width - 10} y={y}>{trunc(value, fit(n.width - 30, 11) - name.length - 1)}</text>
          {:else}
            <text class="row-name" x="12" y={y}>{trunc(value, fit(n.width - 24, 10.5) - 1)}</text>
          {/if}
        {/each}
      </g>
    {/each}
  </svg>
  </div>
</div>

<style>
  .wrap { position: relative; flex: 1; min-width: 0; min-height: 0; display: flex; }
  .canvas { flex: 1; min-width: 0; overflow: auto; padding: var(--s2); }
  .canvas svg { display: block; margin: 0 auto; }
  .zoom {
    position: absolute; top: var(--s2); right: var(--s3); z-index: 1;
    display: flex; gap: 2px; padding: 2px;
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--r);
  }

  .line { fill: none; stroke: var(--border-strong); stroke-width: 1.4; }
  .line.dashed { stroke-dasharray: 5 4; }
  .edge.on .line { stroke: var(--text-2); stroke-width: 1.8; }
  .arrow { fill: var(--border-strong); }
  .arrow.on { fill: var(--text-2); }
  .dim { opacity: .25; }
  .edge, .edge-label, .node { transition: opacity .12s; }

  .edge-label rect { fill: var(--bg); stroke: var(--border); }
  .edge-label text { font-family: var(--mono); font-size: 10.5px; fill: var(--text-3); }
  .edge-label text.head { fill: var(--text-2); font-weight: 600; }
  .edge-label.on rect { stroke: var(--border-strong); }
  .edge-label.on text { fill: var(--text-2); }
  .edge-label.on text.head { fill: var(--text); }

  .node { outline: none; }
  .node.pickable { cursor: pointer; }
  .box { fill: var(--surface); stroke: var(--border-strong); }
  .node.pickable:hover .box { fill: var(--surface-2); }
  .node:focus-visible .box { stroke: var(--accent-line); stroke-width: 2; }
  .node.sel .box { stroke: var(--accent-line); stroke-width: 1.5; }
  .node.missing .box { fill: transparent; stroke-dasharray: 4 3; }
  .bar { fill: var(--st, var(--grey)); }
  .dot { fill: var(--st, var(--grey)); }
  .node.missing .dot { fill: none; stroke: var(--grey); stroke-width: 1.5; }
  .title { font-family: var(--mono); font-size: 12px; font-weight: 600; fill: var(--text); }
  .node.missing .title { fill: var(--text-2); }
  .sub { font-size: 10.5px; fill: var(--text-3); }
  .row-name { font-size: 10.5px; fill: var(--text-3); }
  .row-value { font-family: var(--mono); font-size: 11px; fill: var(--text); text-anchor: end; }
  .kebab { cursor: pointer; outline: none; }
  .kebab rect { fill: transparent; }
  .kebab circle { fill: var(--text-3); }
  .kebab:hover rect, .kebab:focus-visible rect { fill: var(--surface-3); }
  .kebab:focus-visible rect { stroke: var(--accent-line); }
  .kebab:hover circle, .kebab:focus-visible circle { fill: var(--text); }
</style>
