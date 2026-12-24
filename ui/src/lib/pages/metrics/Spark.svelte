<!-- The last 15 minutes of one figure as a line with a faint wash under it; gaps stay gaps, and nothing is drawn
     without data. Decoration beside its number: the number says the value. -->
<script lang="ts">
  import type { BandState, SparkPoint } from '$lib/metrics'
  import { smooth, sparkPath } from '$lib/metricsData'

  export let points: SparkPoint[]
  export let band: BandState | null = null
  /** Average over this many points (counters: 6 windows are a minute) */
  export let average = 1

  const W = 120, H = 28
  $: values = smooth(points.map(p => p[1]), average)
  $: line = sparkPath(values, W, H)
  $: area = line ? `${line}L${values.length > 1 ? W : 0} ${H}L0 ${H}Z` : null
</script>

<svg class="spark" class:warn={band === 'warn'} class:bad={band === 'bad'} viewBox="0 0 {W} {H}" preserveAspectRatio="none" aria-hidden="true">
  {#if line && area}
    <path class="area" d={area} />
    <path class="line" d={line} />
  {/if}
</svg>

<style>
  .spark { display: block; width: 100%; height: 100%; overflow: visible; --c: var(--blue); }
  .warn { --c: var(--yellow); }
  .bad { --c: var(--red); }
  .line { fill: none; stroke: var(--c); stroke-width: 1.25; vector-effect: non-scaling-stroke; stroke-linejoin: round; stroke-linecap: round; }
  .area { fill: var(--c); opacity: 0.1; stroke: none; }
</style>
