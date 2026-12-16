<!-- Draws a metric's explanation diagram with an engine-owned template, fed the live
     value or the declared example. Unknown templates or missing bindings draw nothing (text only). -->
<script lang="ts">
  import type { ComponentType } from 'svelte'
  import type { Buckets, MetricDecl } from '$lib/metrics'
  import { TEMPLATES, diagramOf } from '$lib/metricsData'
  import type { DiagramInput } from '$lib/metricsData'
  import Distance from './Distance.svelte'
  import Ratio from './Ratio.svelte'
  import Latency from './Latency.svelte'
  import Histogram from './Histogram.svelte'
  import Rate from './Rate.svelte'
  import Level from './Level.svelte'

  export let decl: MetricDecl
  /** The headline value, null without data */
  export let value: number | null = null
  export let quantiles: DiagramInput['quantiles'] = null
  export let buckets: Buckets | null = null
  /** Draw this template instead of the declared one (the drawer's distribution) */
  export let force: 'histogram' | null = null
  export let caption = true

  const COMPONENTS: Record<string, ComponentType> = { distance: Distance, ratio: Ratio, latency: Latency, histogram: Histogram, rate: Rate, level: Level }

  $: dia = force ? { template: force, bindings: {} } : diagramOf(decl)
  $: live = value !== null && Number.isFinite(value)
  $: v = live ? value as number : decl.explain?.example ?? 0
  $: ok = !!dia && Number.isFinite(v) && (TEMPLATES as Record<string, string[]>)[dia.template].every(k => typeof dia?.bindings[k] === 'string')
  $: input = {
    value: v, live, decl, bindings: dia?.bindings ?? {},
    // The drawer's distribution (`force`) always draws the real buckets, even with no value in the last minute.
    quantiles: live ? quantiles : null, buckets: live || force ? buckets : null,
  } satisfies DiagramInput
</script>

{#if dia && ok}
  <figure class="dia">
    <svelte:component this={COMPONENTS[dia.template]} {input} />
    {#if caption}<figcaption>{live ? 'Drawn with the live value' : 'Drawn with the example: no data yet'}</figcaption>{/if}
  </figure>
{/if}

<style>
  .dia { margin: 0; }
  .dia :global(svg) { display: block; width: 100%; height: auto; max-height: 150px; overflow: visible; }
  figcaption { font-size: var(--fs-label); color: var(--text-3); text-align: right; margin-top: 2px; }

  .dia :global(.axis) { stroke: var(--border-strong); stroke-width: 1.5; }
  .dia :global(.lbl) { font-size: 11px; fill: var(--text-2); }
  .dia :global(.lbl.strong) { fill: var(--text); font-weight: 600; }
  .dia :global(.tick) { font-family: var(--mono); font-size: 9.5px; fill: var(--text-3); }
  .dia :global(.val) { font-family: var(--mono); font-size: 12.5px; font-weight: 600; fill: var(--text); }
  .dia :global(.val .lbl) { font-family: Inter, sans-serif; font-weight: 400; }
  .dia :global(.zone.ok) { fill: var(--green); opacity: .28; }
  .dia :global(.zone.warn) { fill: var(--yellow); opacity: .38; }
  .dia :global(.zone.bad) { fill: var(--red); opacity: .38; }
  .dia :global(.mark) { stroke: var(--text-2); stroke-width: 1.5; }
  .dia :global(.mark.end) { stroke: var(--blue); }
  .dia :global(.mark.ghost) { stroke: var(--text-3); stroke-dasharray: 3 3; }
  .dia :global(.gap) { stroke: var(--text); stroke-width: 1.3; }
  .dia :global(.head) { fill: var(--text); }
  .dia :global(.dot) { fill: var(--blue); stroke: var(--surface); stroke-width: 2; }
  .dia :global(.bracket) { fill: none; stroke: var(--text-3); stroke-width: 1; }
  .dia :global(.track) { fill: var(--surface-3); }
  .dia :global(.fill) { fill: var(--blue); }
  .dia :global(.fill.b-warn) { fill: var(--yellow); }
  .dia :global(.fill.b-bad) { fill: var(--red); }
  .dia :global(.fill.b-none) { fill: var(--blue); opacity: .8; }
  .dia :global(.thr) { stroke-width: 2; }
  .dia :global(.thr.warn) { stroke: var(--yellow); }
  .dia :global(.thr.bad) { stroke: var(--red); }
  .dia :global(.span) { fill: var(--blue); opacity: .85; }
  .dia :global(.span-ghost) { fill: var(--blue); opacity: .18; }
  .dia :global(.packet) { fill: var(--text); }
  .dia :global(.bar) { fill: var(--blue); opacity: .55; }
  .dia :global(.pin) { stroke-width: 1.3; }
  .dia :global(.pin.p50) { stroke: var(--text); }
  .dia :global(.pin.p90) { stroke: var(--yellow); stroke-dasharray: 3 2; }
  .dia :global(.pin.p99) { stroke: var(--red); stroke-dasharray: 3 2; }
  /* A halo in the panel colour keeps pin labels readable where another pin crosses them. */
  .dia :global(.pin-lbl) { paint-order: stroke; stroke: var(--surface); stroke-width: 3px; stroke-linejoin: round; }
  .dia :global(.pin-lbl.p50) { fill: var(--text); }
  .dia :global(.pin-lbl.p90) { fill: var(--yellow); }
  .dia :global(.pin-lbl.p99) { fill: var(--red); }
  .dia :global(.evt) { stroke: var(--blue); stroke-width: 2; stroke-linecap: round; }
  .dia :global(.needle) { fill: var(--text); }
</style>
