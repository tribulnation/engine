<!-- One metric: the open series as a figure and over the chosen span, the limits it is held against; then every
     series of the metric to switch to, and what the metric measures (`?tab=about`). Reached by `?metric=` (and
     `series=`), so it can be reloaded and shared. -->
<script lang="ts">
  import { goto } from '$app/navigation'
  import { page } from '$app/stores'
  import Markdown from '$lib/components/Markdown.svelte'
  import Diagram from '$lib/components/metrics/diagrams/Diagram.svelte'
  import type { HistoryPoint, MetricHistory, MetricsSummary, SeriesSummary } from '$lib/metrics'
  import {
    RANGES, appendWindows, appendsLive, diagramOf, fmtStat, fmtValue, headline, limitLead, limitsOf, metricHref, metricName,
    periodOf, rangeBounds, scaleOf, statLabel,
  } from '$lib/metricsData'
  import type { Range } from '$lib/metricsData'
  import { liveWindows, loadHistory, metricsHeld, unfolded } from '$lib/metricsStore'
  import { cellOf, metricDetail, seriesWhere } from '$lib/metricsTables'
  import { PAGES, processHref, taskHref, withQuery } from '$lib/routes'
  import Empty from '$lib/ui/Empty.svelte'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import Head from '$lib/ui/Head.svelte'
  import KeyValues from '$lib/ui/KeyValues.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import SegmentedFilter from '$lib/ui/SegmentedFilter.svelte'
  import Tabs from '$lib/ui/Tabs.svelte'
  import { queryParam } from '$lib/url'
  import TimeChart from './TimeChart.svelte'

  export let summary: MetricsSummary
  /** The metric's id, from the URL */
  export let id: string
  /** The open series' id, from the URL; empty opens the worst one */
  export let series: string
  export let range: Range

  /** Series listed before "Show all" */
  const FOLD = 12
  const SPANS: Record<Range, string> = { live: 'the last 15 minutes', '1h': 'the last hour', '24h': 'the last 24 hours', '7d': 'the last 7 days', '30d': 'the last 30 days' }
  const KINDS = { counter: 'counter, shown as a rate', gauge: 'gauge', histogram: 'histogram' }
  const MARK = { ok: 'run', warn: 'warn', bad: 'fail' } as const
  const tab = queryParam('tab', 'series', ['series', 'about'])

  // The search and the tab of the page it was opened from, kept for the way back and for the series' links.
  $: q = $page.url.searchParams.get('q') ?? ''
  $: group = $page.url.searchParams.get('group')
  $: keep = { range, q }
  $: back = withQuery(PAGES.metrics, { q, group })
  $: hrefOf = (series: number) => withQuery(metricHref(id, series, keep), { group, tab: $tab === 'series' ? null : $tab })
  $: detail = metricDetail(summary, id, series === '' ? null : Number(series), $metricsHeld)
  $: s = detail?.open ?? null
  // The definition with the open series' own bands and range (a task's params can set them).
  $: decl = detail ? { ...detail.decl, bands: s?.bands ?? detail.decl.bands, range: s?.range ?? detail.decl.range } : null
  $: name = detail ? metricName(detail.decl) : id
  $: cell = s && decl ? cellOf([s], decl) : null
  $: band = s?.band === 'bad' || s?.band === 'warn' ? s.band : null
  // A rate reads in one period all over the page (the figure, its limits, the chart and the list): the one the first
  // limit reads well in (0 /min against 12 /min and 120 /min), or without limits the one the largest series does.
  $: marks = limitsOf(decl?.bands)
  $: period = decl?.kind !== 'counter' ? undefined
    : periodOf(marks.length ? Math.min(...marks.map(l => Math.abs(l.at))) : Math.max(0, ...list.map(x => Math.abs(x.value ?? 0))))
  $: quotes = new Set(list.map(x => x.quote).filter(Boolean))
  $: scale = detail && period ? scaleOf(detail.decl, list.map(x => x.value), quotes.size === 1 ? [...quotes][0] : null, period) : detail?.scale
  $: now = s && decl ? fmtStat(s.value, decl, period, s.quote) : null
  $: stat = decl ? statLabel(headline(decl)) : ''
  $: clip = s?.stat && s.clip?.[s.stat as 'p50' | 'p90' | 'p99']
  // A yes/no has one limit, whatever the band declares for warn.
  $: limits = decl?.bands ? marks.filter(l => decl!.unit !== 'bool' || headline(decl!) === 'mean' || l.state === 'bad').map(l => {
    const p = fmtStat(l.at, decl!, period, s?.quote)
    // A yes/no has no "under": it is bad when it is the wrong one of the two.
    if (decl!.unit === 'bool' && headline(decl!) !== 'mean') return { ...l, lead: `${l.state} when `, n: decl!.bands!.worse === 'lower' ? 'no' : 'yes', unit: '' }
    return { ...l, lead: limitLead(decl!.bands!, l.state), n: p.n, unit: p.u }
  }) : []
  $: hosts = summary.hosts?.length ?? 1
  // abs bands compare |value|: the drawing shows the size.
  $: drawn = s && s.value !== null && decl?.bands?.abs ? Math.abs(s.value) : s?.value ?? null

  // ── the open series over time ────────────────────────────────────────────────
  let hist: MetricHistory | null = null
  let points: HistoryPoint[] = []
  let loading = false
  let error = ''
  let asked = 0
  /** What the chart on screen is of, so a live frame is never added to another series' points */
  let shownKey = ''

  // Once per series and span: the summary replaces `s` on every live frame.
  let loadedKey = ''
  $: wantKey = s ? `${s.id}|${range}` : ''
  $: if (wantKey !== loadedKey) { loadedKey = wantKey; if (s) load(s, range); else { hist = null; points = [] } }
  async function load(x: SeriesSummary, r: Range) {
    const mine = ++asked
    const [from, to] = rangeBounds(r, Date.now() / 1000)
    loading = true
    error = ''
    try {
      const h = await loadHistory(x, from, to)
      if (mine !== asked) return
      hist = h
      points = h.points
      shownKey = `${x.id}|${r}`
    } catch (e) {
      if (mine !== asked) return
      hist = null
      points = []
      error = e instanceof Error ? e.message : String(e)
    } finally {
      if (mine === asked) loading = false
    }
  }
  // Live: each frame's windows join the chart (closed windows only for counters), and the span moves on with them.
  $: live = appendsLive(range) && hist?.step === 10 && shownKey === wantKey
  $: if ($liveWindows && live && s && decl) {
    points = appendWindows(points, $liveWindows.rows, s.id, rangeBounds(range, $liveWindows.now)[0], decl.kind === 'counter')
  }
  $: span = hist ? (live && $liveWindows ? rangeBounds(range, Math.max(hist.to, $liveWindows.now)) : [hist.from, hist.to]) : null

  $: lastQ = [...points].reverse().find(p => p[6] !== null)
  $: quantiles = lastQ && lastQ[6] !== null && lastQ[7] !== null && lastQ[8] !== null ? { p50: lastQ[6], p90: lastQ[7], p99: lastQ[8] } : null

  // ── its other series ─────────────────────────────────────────────────────────
  $: foldId = `series of ${id}`
  $: all = $unfolded.includes(foldId)
  $: list = detail?.series ?? []
  // The open series is always among those shown.
  $: shown = all || list.length <= FOLD * 1.5 ? list : list.filter((x, i) => i < FOLD || x.id === s?.id)

  let lead: HTMLElement
  async function pick(x: SeriesSummary) {
    // In place: choosing a series is no step to go Back through.
    await goto(hrefOf(x.id), { replaceState: true, noScroll: true, keepFocus: true })
    // Its chart is the answer: where the list has pushed it off the screen (a phone), go to it.
    const box = lead?.getBoundingClientRect()
    if (box && box.top < -120) lead.scrollIntoView({ block: 'start' })
  }
  function toggle() {
    unfolded.update(ids => (all ? ids.filter(x => x !== foldId) : [...ids, foldId]))
  }
</script>

{#if !detail || !decl}
  <Head bare>
    {id}
    <svelte:fragment slot="meta">No such metric. It may belong to a process that is no longer loaded.</svelte:fragment>
    <svelte:fragment slot="actions"><a class="btn" href={back}>All metrics</a></svelte:fragment>
  </Head>
{:else}
  <Head mark={s?.band ? { kind: MARK[s.band], label: s.band === 'ok' ? 'within its limits' : s.band } : null} bare={!s?.band}>
    {name}{#if stat}{' '}<span class="p">{stat}</span>{/if}
    <svelte:fragment slot="meta">
      <a href={back}>Metrics</a>
      {#if s}
        {' '}<span class="sep" aria-hidden="true">·</span>{' '}{#if s.task}<a href={taskHref(s.task)}>{s.task}</a>{:else if !(s.account ?? s.market ?? s.extra)}engine{#if hosts > 1}{' '}{s.host}{/if}{/if}
        {#if seriesWhere(s, s.task ? hosts : 1)}{' '}{seriesWhere(s, s.task ? hosts : 1)}{/if}
      {/if}
    </svelte:fragment>
  </Head>

  {#if !s}
    <p class="none">{detail.decl.no_data ? `${detail.decl.no_data.charAt(0).toUpperCase()}${detail.decl.no_data.slice(1)}.` : 'Nothing has reported it yet.'}</p>
  {:else}
    <section class="lead" bind:this={lead}>
      <p class="figure">
        {#if s.value === null}
          <span class="nil">no value now</span>
        {:else if now}
          <span class="big" class:warn={band === 'warn'} class:bad={band === 'bad'} class:stale={s.flag === 'stale'}>{clip === 'over' ? '≥' : clip === 'under' ? '≤' : ''}{now.n}</span><span class="unit">{now.u}</span>
        {/if}
      </p>
      <p class="limits">
        {#if s.value === null && cell?.reason}{cell.reason}{/if}
        {#each limits as l, i (l.state)}{#if i}<span class="sep">·</span>{/if}{l.lead}{l.n}{#if l.unit}{' '}{l.unit}{/if}{/each}{#if limits.length && detail.decl.per_instance}<span class="sep">·</span>from its params{/if}
        {#if clip}<span class="sep">·</span>beyond the histogram's range, so at least this{/if}
        {#if cell?.window && cell.window > 60}<span class="sep">·</span>from {cell.n} samples in the last 15 minutes{/if}
        {#if s.flag === 'stale'}<span class="sep">·</span><span title="Not set for over 3 times its interval: this is the last value">stale</span>{/if}
        {#if s.flag === 'capped'}<span class="sep">·</span><span title="Label sets beyond the cap were dropped lately: some series are missing">capped</span>{/if}
        {#if detail.decl.prototype}<span class="sep">·</span><span title="Declared or fed by a local demo patch, not shipped strategy code">prototype</span>{/if}
      </p>
      <SegmentedFilter options={RANGES.map(r => ({ id: r.id, label: r.label }))} bind:value={range} label="Span of the chart" />
    </section>

    <section class="chart" class:loading aria-busy={loading}>
      {#if error}
        <ErrorState title="Could not load {SPANS[range]} of it" message={error} busy={loading} on:retry={() => s && load(s, range)} />
      {:else if hist && span && points.length}
        <TimeChart {decl} {points} {period} step={hist.step} from={span[0]} to={span[1]} quote={s.quote ?? null} label="{name} of {s.task ?? s.account ?? s.host} over {SPANS[range]}" />
      {:else if hist}
        <Empty title="Nothing recorded in {SPANS[range]}" icon="pulse" />
      {:else}
        <div class="loading-bar hold" role="status" aria-label="Loading the chart"></div>
      {/if}
    </section>
  {/if}

  <Tabs tabs={[{ id: 'series', label: 'Series' }, { id: 'about', label: 'About' }]} bind:value={$tab} label="Sections of {name}" />
  <div role="tabpanel" aria-labelledby="tab-{$tab}">
    {#if $tab === 'series'}
      {#if list.length === 0}
        <p class="none">It has no series yet.</p>
      {:else}
        <List label="Series of {name}" solo>
          {#each shown as x (x.id)}
            {@const where = seriesWhere(x, hosts)}
            <li>
              <a class="row" class:on={x.id === s?.id} href={hrefOf(x.id)} aria-current={x.id === s?.id ? 'true' : undefined} on:click|preventDefault={() => pick(x)}>
                {#if x.band}<Mark kind={MARK[x.band]} label={x.band === 'ok' ? 'within its limits' : x.band} />{/if}
                <span class="name">{x.task ?? (where ? '' : x.host)}{#if where}<span class="p">{x.task ? ' ' : ''}{where}</span>{/if}</span>
                <span class="when inline fig"><span class="n">{(scale ?? detail.scale).n(x.value)}</span><span class="u">{(scale ?? detail.scale).unit}</span></span>
              </a>
            </li>
          {/each}
          {#if all || shown.length < list.length}
            <li>
              <button type="button" class="row more" aria-expanded={all} on:click={toggle}>
                <svg class="caret" class:open={all} viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>
                <span>{all ? `All ${list.length} series` : `${list.length - shown.length} more`}</span>
              </button>
            </li>
          {/if}
        </List>
      {/if}
    {:else}
      {#if detail.decl.explain?.text}<div class="text"><Markdown content={detail.decl.explain.text} /></div>{/if}
      {#if detail.decl.explain?.formula}<pre class="formula">{detail.decl.explain.formula}</pre>{/if}
      <KeyValues>
        <div><dt>id</dt><dd>{detail.decl.id}</dd></div>
        <div><dt>kind</dt><dd>{KINDS[detail.decl.kind]}</dd></div>
        <div>
          <dt>declared by</dt>
          <dd>{#if detail.decl.group === 'plugin'}<a href={processHref(detail.decl.owner ?? detail.decl.id.split(':')[0])}>{detail.decl.owner ?? detail.decl.id.split(':')[0]}</a>{:else if detail.decl.group === 'std' && detail.decl.feeder}the engine, fed by {detail.decl.feeder}{:else}the engine{/if}</dd>
        </div>
        {#if detail.decl.explain && detail.decl.explain.example !== null}<div><dt>a usual value</dt><dd>{fmtStat(detail.decl.explain.example, detail.decl, undefined, s?.quote).n} {fmtStat(detail.decl.explain.example, detail.decl, undefined, s?.quote).u}</dd></div>{/if}
        {#if s?.every ?? detail.decl.every}<div><dt>set every</dt><dd>{fmtValue(s?.every ?? detail.decl.every, 's')}</dd></div>{/if}
        {#if detail.decl.kind === 'histogram' && decl.range}<div><dt>measures from</dt><dd>{fmtValue(decl.range[0], decl.unit)} to {fmtValue(decl.range[1], decl.unit)}</dd></div>{/if}
        {#if detail.decl.unloaded}<div><dt>now</dt><dd>its process is no longer loaded: history only</dd></div>{/if}
      </KeyValues>
      {#if diagramOf(decl)}
        <div class="drawing"><Diagram {decl} value={drawn} {quantiles} buckets={hist?.buckets ?? null} /></div>
      {/if}
      {#if s && decl.kind === 'histogram' && hist?.buckets && points.length && diagramOf(decl)?.template !== 'histogram'}
        <div class="drawing"><Diagram {decl} value={drawn} buckets={hist.buckets} force="histogram" caption={false} /></div>
      {/if}
    {/if}
  </div>
{/if}

<style>
  [role='tabpanel'] :global(.list) { border-top: 0; margin-top: -16px; }
  .none { margin-top: 24px; padding: 14px 8px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border-soft); font-size: 13px; color: var(--muted); }
  .lead { scroll-margin-top: 72px; display: grid; grid-template-columns: auto minmax(0, 1fr) auto; align-items: baseline; gap: 4px 16px; margin: 20px 0 12px; }
  .big { font-family: var(--font-data); font-size: 28px; font-weight: 500; letter-spacing: -0.02em; line-height: 1.1; font-variant-numeric: tabular-nums; }
  .big.warn { color: var(--yellow-text); }
  .big.bad { color: var(--red-text); }
  .big.stale { color: var(--muted-2); }
  .unit { margin-left: 6px; color: var(--muted-2); font-size: 13px; }
  .nil { font-size: 15px; color: var(--muted); }
  .limits { font-size: 12.5px; color: var(--muted); }
  .sep { margin: 0 6px; color: var(--muted-2); }
  .lead :global(.sf) { align-self: center; }

  .chart { transition: opacity var(--t-fast); }
  .chart.loading { opacity: 0.55; }
  .hold { height: 290px; }

  .row.on { box-shadow: inset 2px 0 0 var(--accent); background: var(--row-hover); }
  .row .p { font-weight: 400; color: var(--muted); }
  /* Figures end at one place and their units start at one. */
  .fig { white-space: nowrap; }
  .fig .n { font-family: var(--font-data); font-size: 13px; font-variant-numeric: tabular-nums; color: var(--text); }
  .fig .u { display: inline-block; min-width: 5ch; margin-left: 6px; text-align: left; font-size: 12px; color: var(--muted-2); }
  .caret { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  .caret.open { transform: rotate(90deg); }

  .text { max-width: 72ch; margin-bottom: 16px; font-size: 13.5px; line-height: 1.6; color: var(--text-soft); }
  .formula { margin-bottom: 16px; font-family: var(--font-data); font-size: 12.5px; padding: 8px 12px; border: 1px solid var(--border); border-radius: var(--radius); white-space: pre-wrap; overflow-wrap: anywhere; }
  dd a { text-decoration: underline; text-decoration-color: var(--border-2); text-underline-offset: 4px; }
  dd a:hover { color: var(--accent-text); text-decoration-color: currentColor; }
  .drawing { max-width: 420px; margin-top: 20px; }
  @media (max-width: 768px) {
    .lead { grid-template-columns: minmax(0, 1fr); margin-top: 16px; }
    .hold { height: 230px; }
  }
</style>
