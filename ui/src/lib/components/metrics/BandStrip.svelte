<!-- The band summary: how many series are bad or warn, and the worst ones, each opening its drawer. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import type { SeriesSummary } from '$lib/metrics'
  import { bandSummary, fmtStat, statLabel, taskOf } from '$lib/metricsData'
  import type { DeclLookup } from '$lib/metricsData'

  export let series: SeriesSummary[]
  export let lookup: DeclLookup

  const dispatch = createEventDispatcher<{ open: { title: string, series: SeriesSummary[], index: number } }>()

  $: sum = bandSummary(series)
  $: banded = series.filter(s => s.band).length
  $: shown = sum.worst.slice(0, 6)

  /** Venue and account series lead with the account, the rest with the task. */
  function where(s: SeriesSummary): string {
    const coin = s.market?.split(':').pop()
    if (s.account) return coin ? `${s.account} ${coin}` : s.account
    return taskOf(s) ?? s.host
  }
  /** The card's name (plug-ins without their process, venue metrics without `venue.`) and the stat that tripped. */
  function what(s: SeriesSummary): string {
    const d = lookup(s)?.decl
    const name = (d?.name ?? s.metric).replace(/^venue\./, '')
    const stat = statLabel(s.stat ?? d?.bands?.on ?? 'last')
    return stat ? `${name} ${stat}` : name
  }
  function value(s: SeriesSummary): string {
    const d = lookup(s)?.decl
    if (!d) return ''
    const p = fmtStat(s.value, d, undefined, s.quote)
    const q = s.stat && s.clip?.[s.stat as 'p50' | 'p90' | 'p99']
    const edge = q === 'over' ? '≥' : q === 'under' ? '≤' : ''
    return edge + (p.u ? `${p.n} ${p.u}` : p.n)
  }
</script>

<div class="strip" class:calm={!sum.bad && !sum.warn}>
  <div class="counts">
    {#if sum.bad || sum.warn}
      <span class="tally bad" class:zero={!sum.bad}><span class="dot"></span><b>{sum.bad}</b> bad</span>
      <span class="tally warn" class:zero={!sum.warn}><span class="dot"></span><b>{sum.warn}</b> warn</span>
    {:else}
      <span class="tally ok"><span class="dot"></span>All {banded} banded series within bands</span>
    {/if}
  </div>
  {#if shown.length}
    <div class="items">
      {#each shown as s (s.id)}
        <button class="item b-{s.band}" on:click={() => dispatch('open', { title: s.metric, series: [s], index: 0 })}>
          <span class="where">{where(s)}</span>
          <span class="metric">{what(s)}</span>
          <span class="val">{value(s)}</span>
        </button>
      {/each}
      {#if sum.worst.length > shown.length}<span class="more">+{sum.worst.length - shown.length} more</span>{/if}
    </div>
  {/if}
  <span class="legend"><b>none lately</b> no events in the window · <b>no data</b> never fed, with the reason</span>
</div>

<style>
  .legend { flex-basis: 100%; font-size: var(--fs-label); color: var(--text-3); }
  .legend b { font-weight: 600; color: var(--text-2); }
  .strip {
    display: flex; align-items: center; gap: var(--s3) var(--s4); flex-wrap: wrap;
    padding: var(--s2) var(--s3); border-radius: var(--r);
    background: var(--surface); border: 1px solid var(--border);
  }
  .counts { display: flex; gap: var(--s3); flex-shrink: 0; }
  .tally { display: inline-flex; align-items: center; gap: 6px; font-size: var(--fs-md); color: var(--text-2); white-space: nowrap; }
  .tally b { font-family: var(--mono); font-weight: 600; color: var(--text); }
  .tally .dot { background: var(--c); }
  .tally.bad { --c: var(--red); }
  .tally.warn { --c: var(--yellow); }
  .tally.ok { --c: var(--green); }
  .tally.zero { opacity: .5; }
  .tally.bad:not(.zero) b { color: var(--red); }
  .tally.warn:not(.zero) b { color: var(--yellow); }

  .items { display: flex; gap: var(--s2); flex-wrap: wrap; min-width: 0; }
  .item {
    display: inline-flex; align-items: baseline; gap: 6px; max-width: 100%;
    padding: 3px var(--s2); border-radius: var(--r-sm); cursor: pointer;
    background: var(--c-dim); border: 1px solid transparent; color: var(--text-2);
    font-size: var(--fs-sm); white-space: nowrap;
  }
  .item:hover { border-color: var(--c); }
  .item.b-bad { --c: var(--red); --c-dim: var(--red-dim); }
  .item.b-warn { --c: var(--yellow); --c-dim: var(--yellow-dim); }
  .where { color: var(--text); font-weight: 500; overflow: hidden; text-overflow: ellipsis; }
  .metric { font-family: var(--mono); font-size: var(--fs-label); color: var(--text-3); }
  .val { font-family: var(--mono); font-weight: 600; color: var(--c); }
  .more { font-size: var(--fs-sm); color: var(--text-3); align-self: center; }
</style>
