<!-- Metrics: what is out of its band on top, then the engine's own figures; the tasks', the venues' and what each
     process measures itself are a tab away (`?group=`). A line is one metric with its series folded into one figure
     of the last minute, and opens the metric. `?q=` keeps the series of a task or an account. -->
<script lang="ts">
  import type { Bands, MetricDecl, MetricsSummary } from '$lib/metrics'
  import { declLookup, fmtStat, headline, limitLead, limitsOf, metricName, statLabel } from '$lib/metricsData'
  import { metricsHeld } from '$lib/metricsStore'
  import { outOfBand, searchSeries, sections, seriesWhere } from '$lib/metricsTables'
  import { PAGES, withQuery } from '$lib/routes'
  import { loaded } from '$lib/stores'
  import Empty from '$lib/ui/Empty.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import SearchField from '$lib/ui/SearchField.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import Tabs from '$lib/ui/Tabs.svelte'
  import { queryParam } from '$lib/url'
  import Spark from './Spark.svelte'

  /** Null while it loads */
  export let summary: MetricsSummary | null

  /** Series out of band listed before "more" */
  const FOLD = 5
  const MARK = { ok: 'run', warn: 'warn', bad: 'fail' } as const

  const q = queryParam('q', '')
  const group = queryParam('group', 'engine', ['engine', 'tasks', 'venues', 'processes'])
  const quiet = queryParam('quiet', '', ['', '1'])
  let all = false

  // With the tasks, not before: what is out of band needs them, and the lines under it would move when it lands.
  $: parts = summary && $loaded ? sections(summary, $q) : null
  $: section = parts?.find(s => s.id === $group) ?? parts?.[0] ?? null
  $: lookup = declLookup(summary?.defs ?? [])
  // Listed are the series out of band and those that were within the last minute, so one at its limit does not jump.
  $: out = summary && $loaded ? outOfBand(searchSeries(summary.series, $q, summary.defs), $metricsHeld) : []
  $: hosts = summary?.hosts?.length ?? 1

  $: open = (metric: string, series: number | null) => withQuery(PAGES.metrics, { metric, series, q: $q, group: $group === 'engine' ? null : $group })

  /** The limits a figure is held against, for its hover: "warn from 50 ms, bad from 250 ms". */
  function limits(decl: MetricDecl, bands: Bands | null | undefined, quote?: string | null): string | null {
    if (!bands) return null
    return limitsOf(bands).map(l => {
      const p = fmtStat(l.at, decl, undefined, quote)
      return `${limitLead(bands, l.state)}${p.n}${p.u ? ` ${p.u}` : ''}`
    }).join(', ') || null
  }
</script>

{#if summary?.state === 'failed'}
  <p class="stopped" role="alert">The metrics store stopped writing. These are its last figures.</p>
{/if}

<div class="tools"><SearchField bind:value={$q} main label="Filter the metrics by name, task or account" /></div>

{#if !parts}
  <Skeleton rows={5} label="Loading the metrics" />
{:else if !section}
  <Empty title="No metric matches “{$q.trim()}”" icon="magnifying-glass">
    <svelte:fragment slot="actions"><button type="button" class="btn" on:click={() => { $q = '' }}>Clear</button></svelte:fragment>
  </Empty>
{:else}
  {#if out.length}
    <div class="out">
      <List label="Out of band">
        {#each all ? out : out.slice(0, FOLD) as s (s.id)}
          {@const decl = lookup(s)?.decl}
          {#if decl}
            {@const p = fmtStat(s.value, decl, undefined, s.quote)}
            {@const where = seriesWhere(s, hosts)}
            <li>
              <a class="row" href={open(decl.id, s.id)} title={limits(decl, s.bands ?? decl.bands, s.quote)}>
                {#if s.band === 'bad' || s.band === 'warn'}<Mark kind={MARK[s.band]} label={s.band} />{:else}<Mark kind="stop" label="back within its limits" />{/if}
                <span class="name">{s.task ?? 'engine'}{#if where}{' '}<span class="p">{where}</span>{/if}</span>
                <span class="of">{metricName(decl)}{statLabel(headline(decl)) ? ` ${statLabel(headline(decl))}` : ''}</span>
                <span class="when fig"><span class="n">{p.n}</span><span class="u">{p.u}</span></span>
              </a>
            </li>
          {/if}
        {/each}
        {#if out.length > FOLD}
          <li>
            <button type="button" class="row more" aria-expanded={all} on:click={() => { all = !all }}>
              <svg class="caret" class:open={all} viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>
              <span>{out.length - FOLD} more out of band</span>
            </button>
          </li>
        {/if}
      </List>
    </div>
  {/if}

  {#if parts.length > 1}<Tabs tabs={parts.map(s => ({ id: s.id, label: s.label }))} bind:value={$group} label="Metrics of" />{/if}
  <div role={parts.length > 1 ? 'tabpanel' : undefined} aria-labelledby={parts.length > 1 ? `tab-${section.id}` : undefined}>
    {#if section.rows.length + section.quiet.length === 0}
      <Empty title="Nothing is measured yet" icon="pulse" />
    {:else}
      <List label="{section.label} metrics">
        {#each section.rows as r (r.decl.id)}
          {@const stat = statLabel(headline(r.decl))}
          <li>
            <a class="row" href={open(r.decl.id, r.lead)} title={limits(r.decl, r.cell.bands, r.cell.quote)}>
              {#if r.cell.band}<Mark kind={MARK[r.cell.band]} label={r.cell.band === 'ok' ? 'within its limits' : r.cell.band} />{/if}
              <span class="name">{#if r.owner}<span class="p">{r.owner}/</span>{/if}{r.name}{#if stat}{' '}<span class="p">{stat}</span>{/if}</span>
              <!-- A breakdown (stacks by status) has no one line to draw: its series are on its page. -->
              <span class="spark">{#if !(r.decl.extra && r.cell.series.length > 1)}<Spark points={r.cell.spark} band={r.cell.band} average={r.decl.kind === 'counter' ? 6 : 1} />{/if}</span>
              <span class="when inline fig"><span class="n">{r.n}</span><span class="u">{r.unit}</span></span>
            </a>
          </li>
        {/each}
        {#if section.quiet.length}
          <li>
            <button type="button" class="row more" aria-expanded={$quiet === '1'} on:click={() => { $quiet = $quiet ? '' : '1' }}>
              <svg class="caret" class:open={$quiet === '1'} viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>
              <span>{section.quiet.length} without data</span>
            </button>
          </li>
          {#if $quiet === '1'}
            {#each section.quiet as r (r.decl.id)}
              <li>
                <a class="row off" href={open(r.decl.id, null)}>
                  <span class="name">{#if r.owner}<span class="p">{r.owner}/</span>{/if}{r.name}</span>
                  <span class="why">{r.cell.reason}</span>
                </a>
              </li>
            {/each}
          {/if}
        {/if}
      </List>
    {/if}
  </div>
{/if}

<style>
  .tools { display: flex; margin: 24px 0 16px; }
  .stopped { margin-top: 12px; font-size: 13px; color: var(--yellow-text); }
  /* The line under the tabs is the top of the list. */
  [role='tabpanel'] :global(.list) { border-top: 0; margin-top: -16px; }
  .out :global(.name .p), .row :global(.p) { font-weight: 400; color: var(--muted); }
  .spark { grid-column: 3; grid-row: 1; width: 120px; height: 20px; margin-top: 1px; }
  /* Figures end at one place and their units start at one: the unit has a column of its own. */
  .fig { white-space: nowrap; }
  .fig .n { font-family: var(--font-data); font-size: 13px; font-variant-numeric: tabular-nums; color: var(--text); }
  .fig .u { display: inline-block; min-width: 7ch; margin-left: 6px; text-align: left; font-size: 12px; color: var(--muted-2); }
  .row.off .why { color: var(--muted-2); font-family: var(--font-body); font-size: 12.5px; }
  .caret { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  .caret.open { transform: rotate(90deg); }
  @media (max-width: 768px) {
    .tools { margin-top: 20px; }
    .spark { display: none; }
    .fig .u { min-width: 5ch; }
  }
</style>
