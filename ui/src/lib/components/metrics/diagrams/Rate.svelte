<!-- rate(event, window): event ticks drifting along a window, with the tally per window. -->
<script lang="ts">
  import { fmtRate, windowSecs } from '$lib/metricsData'
  import type { DiagramInput } from '$lib/metricsData'
  import { reducedMotion } from './motion'

  export let input: DiagramInput

  const W = 320, L = 20, R = 300, Y = 62, MAX = 36
  $: ({ value: v, bindings } = input)
  $: secs = windowSecs(bindings.window ?? '') ?? 60
  $: count = Math.max(0, v * secs)
  $: per = count > MAX ? Math.ceil(count / MAX) : 1
  $: n = Math.min(MAX, Math.round(count / per))
  /** Golden-ratio spacing: evenly spread but irregular, and the same on every render */
  $: ticks = Array.from({ length: n }, (_, i) => ((i * 0.618034 + 0.31) % 1))
  const still = reducedMotion()
  $: tally = count >= 10 ? Math.round(count).toString() : count >= 1 ? count.toFixed(1) : count > 0 ? count.toPrecision(1) : '0'
</script>

<svg viewBox="0 0 {W} 120" role="img" aria-label="{tally} {bindings.event} per {bindings.window}">
  <defs><clipPath id="rate-clip"><rect x={L} y="0" width={R - L} height="120" /></clipPath></defs>
  <path class="bracket" d="M{L} {Y - 26}v-6H{R}v6" />
  <text class="lbl" x={W / 2} y={Y - 38} text-anchor="middle">one window: {bindings.window}</text>
  <line class="axis" x1={L} x2={R} y1={Y} y2={Y} />
  <g clip-path="url(#rate-clip)">
    <g>
      {#each [0, 1] as copy}
        {#each ticks as t}
          <line class="evt" x1={L + (t + copy) * (R - L)} x2={L + (t + copy) * (R - L)} y1={Y - 14} y2={Y} />
        {/each}
      {/each}
      {#if !still && n}<animateTransform attributeName="transform" type="translate" from="0 0" to="{-(R - L)} 0" dur="14s" repeatCount="indefinite" />{/if}
    </g>
  </g>
  <text class="val" x={L} y={Y + 24}>{tally}<tspan class="lbl" dx="5">{bindings.event}{count === 1 ? '' : 's'} per {bindings.window}</tspan></text>
  <text class="tick" x={R} y={Y + 24} text-anchor="end">{fmtRate(v).n}{fmtRate(v).u}</text>
  {#if per > 1}<text class="tick" x={L} y={Y + 42}>each tick is {per} {bindings.event}s</text>{/if}
  {#if !n}<text class="tick" x={W / 2} y={Y - 8} text-anchor="middle">none in this window</text>{/if}
</svg>
