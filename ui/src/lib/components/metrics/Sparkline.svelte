<!-- A hand-rolled sparkline: the line with a faint area under it; gaps stay gaps. -->
<script lang="ts">
  import type { BandState, SparkPoint } from '$lib/metrics'
  import { smooth, sparkPath } from '$lib/metricsData'

  export let points: SparkPoint[]
  export let band: BandState | null = null
  export let width = 120
  export let height = 28
  /** Average over this many points (counters: 6 windows = 1 min) */
  export let average = 1

  $: values = smooth(points.map(p => p[1]), average)
  $: line = sparkPath(values, width, height)
  $: lastX = values.length > 1 ? width : 0
  $: area = line ? `${line}L${lastX} ${height}L0 ${height}Z` : null
</script>

<svg class="spark b-{band ?? 'none'}" viewBox="0 0 {width} {height}" preserveAspectRatio="none" aria-hidden="true">
  {#if line && area}
    <path class="area" d={area} />
    <path class="line" d={line} />
  {:else}
    <line class="none" x1="0" x2={width} y1={height - 1} y2={height - 1} />
  {/if}
</svg>

<style>
  .spark { display: block; width: 100%; height: 100%; overflow: visible; --c: var(--blue); }
  .b-warn { --c: var(--yellow); }
  .b-bad { --c: var(--red); }
  .line { fill: none; stroke: var(--c); stroke-width: 1.4; vector-effect: non-scaling-stroke; stroke-linejoin: round; stroke-linecap: round; }
  .area { fill: var(--c); opacity: .09; stroke: none; }
  .none { stroke: var(--border-strong); stroke-width: 1; stroke-dasharray: 2 3; vector-effect: non-scaling-stroke; }
</style>
