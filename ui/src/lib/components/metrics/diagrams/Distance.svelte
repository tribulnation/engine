<!-- distance(a, b): a number line from b to a, the gap as an arrow, band zones along the line. -->
<script lang="ts">
  import { fmtValue, resolvedBands } from '$lib/metricsData'
  import type { DiagramInput } from '$lib/metricsData'
  import { glide } from './motion'

  export let input: DiagramInput

  const W = 320, L = 24, R = 296, Y = 74
  $: ({ value: v, decl, bindings } = input)
  $: b = resolvedBands(decl.bands)
  $: span = Math.max(Math.abs(v), b ? Math.max(Math.abs(b.warn), Math.abs(b.bad)) * 1.6 : 0, 1e-9)
  $: lo = Math.min(0, v, b ? Math.min(b.warn, b.bad) : 0) - span * 0.15
  $: hi = Math.max(0, v, b ? Math.max(b.warn, b.bad) : 0) + span * 0.35
  $: x = (t: number) => L + ((t - lo) / (hi - lo)) * (R - L)
  $: zones = b ? zonesOf(b.warn, b.bad, b.worse) : []
  const pos = glide(0)
  $: pos.set(v)

  function zonesOf(warn: number, bad: number, worse: 'higher' | 'lower'): { cls: string, from: number, to: number }[] {
    return worse === 'lower'
      ? [{ cls: 'bad', from: lo, to: bad }, { cls: 'warn', from: bad, to: warn }, { cls: 'ok', from: warn, to: hi }]
      : [{ cls: 'ok', from: lo, to: warn }, { cls: 'warn', from: warn, to: bad }, { cls: 'bad', from: bad, to: hi }]
  }
  /** The warn and bad ticks, pushed apart when they would overlap. */
  $: ticks = !b ? [] : (() => {
    if (b.noWarn) return [{ v: b.bad, x: x(b.bad), anchor: 'middle' }]
    const [p, q] = [b.warn, b.bad].sort((m, n) => m - n)
    const close = x(q) - x(p) < 40
    return [
      { v: p, x: close ? x(p) - 2 : x(p), anchor: close ? 'end' : 'middle' },
      { v: q, x: close ? x(q) + 2 : x(q), anchor: close ? 'start' : 'middle' },
    ]
  })()
  $: x0 = x(0)
  $: xa = x($pos)
  $: short = Math.abs(xa - x0) < 16
</script>

<svg viewBox="0 0 {W} 120" role="img" aria-label="{bindings.a} is {fmtValue(v, decl.unit)} from {bindings.b}">
  {#each zones as z}
    {#if z.to > z.from}<rect class="zone {z.cls}" x={x(z.from)} y={Y - 3} width={x(z.to) - x(z.from)} height="6" rx="1" />{/if}
  {/each}
  {#if !zones.length}<line class="axis" x1={L} x2={R} y1={Y} y2={Y} />{/if}
  {#if b}
    {#each ticks as t}<text class="tick" x={t.x} y={Y + 18} text-anchor={t.anchor}>{fmtValue(t.v, decl.unit)}</text>{/each}
  {/if}

  <line class="mark" x1={x0} x2={x0} y1={Y - 14} y2={Y + 8} />
  <text class="lbl" x={x0} y={Y + 32} text-anchor="middle">{bindings.b}</text>

  {#if short}
    <!-- Too short for an arrow: the value and label sit beside the mark instead of on it. -->
    <text class="val" x={x0 + 10} y={Y - 22} text-anchor="start">{fmtValue(v, decl.unit)}</text>
  {:else}
    <line class="gap" x1={x0} x2={xa} y1={Y - 26} y2={Y - 26} />
    <path class="head" d="M{xa} {Y - 26}l{xa >= x0 ? -6 : 6} -3.5v7z" />
    <text class="val" x={(x0 + xa) / 2} y={Y - 34} text-anchor="middle">{fmtValue(v, decl.unit)}</text>
  {/if}

  <circle class="dot" cx={xa} cy={Y} r="5.5" />
  <text class="lbl strong" x={short ? x0 + 10 : xa} y={Y - 50 < 12 ? 12 : Y - 50} text-anchor={short ? 'start' : xa > W - 60 ? 'end' : xa < 60 ? 'start' : 'middle'}>{bindings.a}</text>
</svg>
