<!-- The Metrics page: range and filters, the band summary, then Engine, Tasks,
     Venues & accounts and Strategy. Cards and cells open the drawer. -->
<script lang="ts">
  import type { SeriesSummary } from '$lib/metrics'
  import { NO_FILTERS, RANGES, filterOptions, filterSeries } from '$lib/metricsData'
  import type { Filters } from '$lib/metricsData'
  import { ACCOUNT_COLS, TASK_COLS, buildPage } from '$lib/metricsTables'
  import { metricsError, metricsFilters, metricsRange, metricsSummary, openMetric } from '$lib/metricsStore'
  import { mock } from '$lib/stores'
  import BandStrip from './BandStrip.svelte'
  import MetricCard from './MetricCard.svelte'
  import MetricDrawer from './MetricDrawer.svelte'
  import MetricTable from './MetricTable.svelte'
  import QuietCards from './QuietCards.svelte'
  import type { Card } from '$lib/metricsTables'

  const FILTERS: [keyof Filters, string][] = [['task', 'All tasks'], ['account', 'All accounts'], ['market', 'All markets']]

  $: sum = $metricsSummary
  /** Definitions a local demo patch declares or feeds (`prototype`): badged, and one line under the title. */
  $: protoDefs = sum?.defs.filter(d => d.prototype) ?? []
  $: protoIds = new Set(protoDefs.map(d => d.id))
  $: accountCols = ACCOUNT_COLS.map(c => (c.metrics.some(m => protoIds.has(m)) ? { ...c, proto: true } : c))
  $: page = sum ? buildPage(sum, $metricsFilters) : null
  $: opts = sum ? filterOptions(sum.series) : { task: [], account: [], market: [] }
  $: visible = sum ? filterSeries(sum.series, $metricsFilters) : []
  $: filtered = !!($metricsFilters.task || $metricsFilters.account || $metricsFilters.market)
  $: taskRows = page?.tasks.map(t => ({
    key: t.task, head: t.task.slice(t.process.length + 1), sub: t.process, band: t.band,
    down: t.cells.up.value !== null && t.cells.up.value < 0.5, cells: t.cells,
  })) ?? []
  $: accountRows = page?.accounts.map(a => ({ key: a.account, head: a.account, band: a.band, cells: a.cells })) ?? []

  /** A card with nothing to draw: no series, no multiples, no error. */
  const empty = (c: Card) => !c.error && !c.multiples.length && c.total.value === null && !c.total.series.length
  const full = (cs: Card[]) => cs.filter(c => !empty(c))
  const quiet = (cs: Card[]) => cs.filter(empty)

  function open(e: CustomEvent<{ title: string, series: SeriesSummary[], index: number }>) {
    openMetric.set({ metric: e.detail.title, series: e.detail.series, index: e.detail.index })
  }
  function setFilter(k: keyof Filters, v: string) {
    metricsFilters.update(f => ({ ...f, [k]: v }))
  }
</script>

<div class="page mv">
  <div class="top">
    <div class="titles">
      <h1 class="page-title">Metrics</h1>
      {#if sum}
        <span class="page-sub">{visible.length} series · {page?.tasks.length ?? 0} tasks · {page?.accounts.length ?? 0} accounts{#if $mock} · <span class="mono">?mock=1</span> fixture{/if}</span>
        {#if protoDefs.length}<span class="proto-line">Strategy and std values marked <span class="proto-tag">prototype</span> come from a local demo patch, not shipped strategy code.</span>{/if}
      {/if}
    </div>
    <div class="seg" role="radiogroup" aria-label="Range">
      {#each RANGES as r (r.id)}
        <button class="seg-btn" class:on={$metricsRange === r.id} role="radio" aria-checked={$metricsRange === r.id} on:click={() => metricsRange.set(r.id)}>
          {#if r.id === 'live'}<span class="live-dot" class:on={$metricsRange === 'live'}></span>{/if}{r.label}
        </button>
      {/each}
    </div>
  </div>

  {#if sum}
    <div class="filters">
      {#each FILTERS as [key, all] (key)}
        <label class="flt" class:set={$metricsFilters[key]}>
          <span class="sr">{key}</span>
          <select value={$metricsFilters[key]} on:change={e => setFilter(key, e.currentTarget.value)}>
            <option value="">{all}</option>
            {#each opts[key] as o (o)}<option value={o}>{o}</option>{/each}
          </select>
          <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
        </label>
      {/each}
      {#if filtered}<button class="btn ghost small" on:click={() => metricsFilters.set({ ...NO_FILTERS })}>Clear</button>{/if}
      {#if $metricsRange !== 'live'}<span class="hint">Cards show the last 15 min; charts in the drawer follow the range.</span>{/if}
    </div>
  {/if}

  {#if !sum}
    <div class="empty">
      {#if $metricsError}
        <div class="empty-title">Metrics are not available</div>
        <div class="empty-hint">The manager answered <span class="mono">{$metricsError}</span>. It may predate metrics.</div>
      {:else}
        <div class="empty-title">Loading metrics…</div>
      {/if}
    </div>
  {:else if page}
    <BandStrip series={visible} lookup={page.lookup} on:open={open} />

    <section class="sec">
      <header class="sec-hdr"><h2>Engine</h2><span class="sec-sub">Event loop, CPU and memory of each engine process</span></header>
      <div class="grid">
        {#each full(page.engine) as c (c.key)}<MetricCard card={c} on:open={open} />{/each}
      </div>
      <QuietCards cards={quiet(page.engine)} />
    </section>

    <section class="sec">
      <header class="sec-hdr"><h2>Tasks</h2><span class="sec-sub">Lifecycle and timing of every running task</span></header>
      {#if taskRows.length}
        <MetricTable rows={taskRows} cols={TASK_COLS} rowLabel="task" sparks={['loop', 'inbox']} period="h" fold={8} compact on:open={open} />
      {:else}
        <div class="blank">No task series{filtered ? ' match the filters' : ' yet'}.</div>
      {/if}
      <div class="grid">
        {#each full(page.taskCards) as c (c.key)}<MetricCard card={c} on:open={open} />{/each}
      </div>
      <QuietCards cards={quiet(page.taskCards)} />
    </section>

    <section class="sec">
      <header class="sec-hdr"><h2>Venues & accounts</h2><span class="sec-sub">Every venue call, fills, feeds and margin, per account; rates per minute</span></header>
      {#if accountRows.length}
        <MetricTable rows={accountRows} cols={accountCols} rowLabel="account" sparks={['placed', 'write_rtt', 'calls', 'feed_down']} bars={['margin']} period="min" on:open={open} />
      {:else}
        <div class="blank">No venue calls{filtered ? ' match the filters' : ' yet'}.</div>
      {/if}
      <div class="grid">
        {#each full([...page.venueCards, ...page.std]) as c (c.key)}<MetricCard card={c} on:open={open} />{/each}
      </div>
      <QuietCards cards={quiet([...page.venueCards, ...page.std])} />
    </section>

    <section class="sec">
      <header class="sec-hdr"><h2>Strategy</h2><span class="sec-sub">Metrics the strategies declare, by process</span></header>
      {#each page.plugins as p (p.process)}
        <div class="proc">
          <h3 class="proc-name"><span class="mono">{p.process}</span><span class="chip">plug-in</span></h3>
          <div class="grid">
            {#each full(p.cards) as c (c.key)}<MetricCard card={c} on:open={open} />{/each}
          </div>
          <QuietCards cards={quiet(p.cards)} />
        </div>
      {:else}
        <div class="blank">No process declares metrics yet. A strategy adds one next to its States: <span class="mono">quote_edge = Histogram('bps', …)</span>.</div>
      {/each}
    </section>
  {/if}
</div>

<MetricDrawer />

<style>
  .proto-line { display: block; font-size: var(--fs-sm); color: var(--text-3); margin-top: 2px; }
  .proto-tag {
    font-size: var(--fs-label); font-weight: 600; color: var(--purple, var(--accent));
    padding: 0 5px; border-radius: 999px; border: 1px dashed color-mix(in srgb, var(--purple, var(--accent)) 55%, transparent);
  }
  .mv { display: flex; flex-direction: column; gap: var(--s4); padding-bottom: var(--s6); }
  .top { display: flex; align-items: center; justify-content: space-between; gap: var(--s3); flex-wrap: wrap; }
  .titles { display: flex; align-items: baseline; gap: var(--s3); flex-wrap: wrap; min-width: 0; }
  h1.page-title { font-size: var(--fs-xl); }

  .seg { display: inline-flex; padding: 2px; gap: 2px; border-radius: var(--r); background: var(--surface); border: 1px solid var(--border); }
  .seg-btn {
    display: inline-flex; align-items: center; gap: 6px; height: 26px; padding: 0 var(--s3);
    border: none; border-radius: var(--r-sm); background: none; color: var(--text-2);
    font-size: var(--fs-sm); font-weight: 500; cursor: pointer; font-variant-numeric: tabular-nums;
  }
  .seg-btn:hover { color: var(--text); }
  .seg-btn.on { background: var(--surface-3); color: var(--text); }
  .live-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--text-3); }
  .live-dot.on { background: var(--green); animation: pulse 2.2s infinite; }
  @media (prefers-reduced-motion: reduce) { .live-dot.on { animation: none; } }

  .filters { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; margin-top: calc(-1 * var(--s1)); }
  .flt { position: relative; display: inline-flex; align-items: center; color: var(--text-3); }
  .flt select {
    appearance: none; -webkit-appearance: none; height: 28px; padding: 0 26px 0 var(--s3);
    border-radius: 999px; border: 1px solid var(--border); background: var(--surface); color: var(--text-2);
    font: inherit; font-size: var(--fs-sm); cursor: pointer; max-width: 210px;
  }
  .flt select:hover { border-color: var(--border-strong); color: var(--text); }
  .flt.set select { border-color: var(--accent-line); color: var(--text); background: var(--accent-dim); }
  .flt svg { position: absolute; right: 10px; pointer-events: none; }
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
  .hint { font-size: var(--fs-sm); color: var(--text-3); }

  .sec { display: flex; flex-direction: column; gap: var(--s3); margin-top: var(--s3); }
  .sec-hdr { display: flex; align-items: baseline; gap: var(--s3); flex-wrap: wrap; }
  .sec-hdr h2 { font-size: var(--fs-lg); font-weight: 600; letter-spacing: -.01em; }
  .sec-sub { font-size: var(--fs-sm); color: var(--text-3); }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: var(--s3); }
  .grid :global(.card.wide) { grid-row: span 1; }
  .proc { display: flex; flex-direction: column; gap: var(--s2); }
  .proc + .proc { margin-top: var(--s3); }
  .proc-name { display: flex; align-items: center; gap: var(--s2); font-size: var(--fs-md); font-weight: 600; color: var(--text-2); }
  .blank { font-size: var(--fs-sm); color: var(--text-3); padding: var(--s4); border: 1px dashed var(--border); border-radius: var(--r); }

  @media (max-width: 720px) {
    .grid { grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: var(--s2); }
    .grid :global(.card.wide) { grid-column: 1 / -1; }
    .top { gap: var(--s2); }
    .seg { width: 100%; }
    .seg-btn { flex: 1; justify-content: center; padding: 0; }
    .flt select { max-width: 150px; }
    .sec-sub { display: none; }
  }
</style>
