<!-- A cell's value in its unit, coloured by band; "no data" (never 0) with the reason when missing. -->
<script lang="ts">
  import { fmtStat } from '$lib/metricsData'
  import type { Period } from '$lib/metricsData'
  import type { Cell } from '$lib/metricsTables'

  export let cell: Cell
  export let size: 'lg' | 'md' | 'sm' = 'md'
  /** Show the reason under the value instead of only as a tooltip */
  export let explain = false
  /** A fixed period for rates, so a column reads alike */
  export let period: Period | undefined = undefined

  $: parts = cell.decl ? fmtStat(cell.value, cell.decl, period, cell.quote) : { n: '—', u: '' }
  $: stale = cell.flag === 'stale'
  // A quantile in the over/under slot is the range edge: the real value is beyond it.
  $: edge = cell.clip === 'over' ? '≥' : cell.clip === 'under' ? '≤' : ''
  $: title = stale ? 'Stale: not set for over 3 × its interval; the last value is shown' : edge ? `Beyond the histogram range: the value is ${edge} the range edge` : ''
</script>

{#if cell.value === null && cell.series.length && !cell.series.some(x => x.stale)}
  <span class="v none {size}" title={cell.reason ?? 'No events in the last window'}>none lately</span>
  {#if explain}<span class="why">{cell.reason ?? 'no events in the last window'}</span>{/if}
{:else if cell.value === null}
  <span class="v none {size}" title={cell.reason ?? ''}>no data</span>
  {#if explain && cell.reason}<span class="why">{cell.reason}</span>{/if}
{:else}
  <span class="v {size} b-{cell.band ?? 'none'}" class:zero={cell.value === 0} class:stale {title}>{#if edge}<span class="edge">{edge}</span>{/if}<span class="n">{parts.n}</span>{#if parts.u}<span class="u">{parts.u}</span>{/if}</span>
  {#if cell.window && cell.window > 60}<span class="win" title="No sample in the last minute: judged on the last 15 minutes">n {cell.n} / 15 min</span>{/if}
{/if}

<style>
  .v { font-family: var(--mono); font-variant-numeric: tabular-nums; color: var(--text); white-space: nowrap; letter-spacing: -.01em; }
  .v.lg { font-size: 22px; font-weight: 500; line-height: 1.15; }
  .v.md { font-size: var(--fs-md); font-weight: 500; }
  .v.sm { font-size: var(--fs-sm); }
  .u { color: var(--text-3); margin-left: .28em; font-size: .72em; font-weight: 500; letter-spacing: 0; }
  .lg .u { font-size: .55em; }
  .zero .n { color: var(--text-3); }
  .b-warn .n { color: var(--yellow); }
  .b-bad .n { color: var(--red); }
  .stale .n, .stale .edge { color: var(--text-3); }
  .edge { color: var(--text-3); margin-right: .15em; font-size: .8em; }
  .none { font-family: inherit; color: var(--text-3); font-weight: 400; letter-spacing: 0; }
  .none.lg { font-size: var(--fs-lg); }
  .win { display: block; font-size: var(--fs-label); color: var(--text-3); font-family: var(--mono); white-space: nowrap; }
  .why { display: block; font-size: var(--fs-sm); color: var(--text-3); line-height: 1.4; margin-top: 2px; }
</style>
