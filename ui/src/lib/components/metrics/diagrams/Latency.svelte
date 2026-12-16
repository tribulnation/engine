<!-- latency(start, end): two events on a time axis; a packet travels the p50 span, p99 is a ghost. -->
<script lang="ts">
  import { fmtValue } from '$lib/metricsData'
  import type { DiagramInput } from '$lib/metricsData'
  import { glide, reducedMotion } from './motion'

  export let input: DiagramInput

  const W = 320, L = 28, R = 292, Y = 62
  $: ({ decl, bindings } = input)
  $: q = input.quantiles ?? { p50: input.value, p90: input.value * 2.2, p99: input.value * 4 }
  $: max = Math.max(q.p99, q.p50) * 1.12 || 1
  $: x = (t: number) => L + (t / max) * (R - L)
  const p50 = glide(0), p99 = glide(0)
  $: p50.set(q.p50)
  $: p99.set(q.p99)
  const still = reducedMotion()
  $: x50 = x($p50)
  $: x99 = x($p99)
  $: unit = decl.unit
</script>

<svg viewBox="0 0 {W} 120" role="img" aria-label="From {bindings.start} to {bindings.end}: p50 {fmtValue(q.p50, unit)}, p99 {fmtValue(q.p99, unit)}">
  <line class="axis" x1={L} x2={R} y1={Y} y2={Y} />
  <rect class="span-ghost" x={x50} y={Y - 5} width={Math.max(0, x99 - x50)} height="10" rx="2" />
  <rect class="span" x={L} y={Y - 5} width={Math.max(0, x50 - L)} height="10" rx="2" />

  <!-- start above the axis, end and its p50 below it, the p99 ghost above on the right: labels never meet -->
  <line class="mark" x1={L} x2={L} y1={Y - 18} y2={Y + 8} />
  <text class="lbl strong" x={L - 4} y={Y - 24}>{bindings.start}</text>

  <line class="mark end" x1={x50} x2={x50} y1={Y - 8} y2={Y + 18} />
  <text class="lbl strong" x={x50} y={Y + 32} text-anchor={x50 < L + 50 ? 'start' : x50 > W - 70 ? 'end' : 'middle'} dx={x50 < L + 50 ? -4 : 0}>{bindings.end}</text>
  <text class="val" x={x50} y={Y + 48} text-anchor={x50 < L + 50 ? 'start' : x50 > W - 70 ? 'end' : 'middle'} dx={x50 < L + 50 ? -4 : 0}>{`p50 ${fmtValue(q.p50, unit)}`}</text>

  <line class="mark ghost" x1={x99} x2={x99} y1={Y - 18} y2={Y + 8} />
  <text class="tick" x={x99} y={Y - 24} text-anchor={x99 > W - 50 ? 'end' : 'middle'}>{`p99 ${fmtValue(q.p99, unit)}`}</text>

  <circle class="packet" cx={still ? x50 : L} cy={Y} r="4">
    {#if !still}<animate attributeName="cx" values="{L};{x50};{x50}" keyTimes="0;0.7;1" dur="1.8s" repeatCount="indefinite" />{/if}
  </circle>
</svg>
