<!-- A table of cells (tasks or accounts): value plus a small sparkline per cell; a cell opens its drawer.
     Phones get one card per row. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import type { SeriesSummary } from '$lib/metrics'
  import { leadIndex } from '$lib/metricsTables'
  import type { Cell } from '$lib/metricsTables'
  import { fmtStat, resolvedBands, thresholds } from '$lib/metricsData'
  import type { Period } from '$lib/metricsData'
  import Sparkline from './Sparkline.svelte'
  import Value from './Value.svelte'

  type Row = { key: string, head: string, sub?: string, band: string | null, down?: boolean, cells: Record<string, Cell> }

  export let rows: Row[]
  export let cols: { id: string, label: string, tip?: string, proto?: boolean }[]
  export let rowLabel: string
  /** Columns that get a sparkline under the value */
  export let sparks: string[] = []
  /** Columns drawn as a fill bar (ratios against 1) */
  export let bars: string[] = []
  /** Rows shown before "Show all": flagged rows come first and always show */
  export let fold = 0
  /** The period rates read in */
  export let period: Period | undefined = undefined
  /** Phones: healthy rows (no band, not down) collapse to one line until tapped */
  export let compact = false

  const dispatch = createEventDispatcher<{ open: { title: string, series: SeriesSummary[], index: number } }>()

  function open(row: Row, col: { id: string, label: string }) {
    const c = row.cells[col.id]
    if (c.series.length) dispatch('open', { title: `${col.label} · ${row.head}`, series: c.series, index: leadIndex(c.series) })
  }
  let all = false
  const rank = (r: Row) => (r.band === 'bad' || r.down ? 0 : r.band === 'warn' ? 1 : 2)
  $: sorted = fold ? [...rows].sort((a, b) => rank(a) - rank(b) || a.key.localeCompare(b.key)) : rows
  $: limit = Math.max(fold, sorted.filter(r => rank(r) < 2).length)
  $: shown = fold && !all ? sorted.slice(0, limit) : sorted
  $: hidden = sorted.length - shown.length
  // Columns no row has a series for fold into one line under the table, with their reason.
  $: shownCols = cols.filter(c => rows.some(r => r.cells[c.id]?.series.length))
  $: quiet = cols.filter(c => !shownCols.includes(c)).map(c => ({ label: c.label, reason: rows.map(r => r.cells[c.id]?.reason).find(Boolean) ?? 'no data' }))
  $: quietText = [...new Set(quiet.map(q => q.reason))].map(reason => `${quiet.filter(q => q.reason === reason).map(q => q.label).join(', ')}: ${reason}`)
  /** Tooltip and accessible name: value, band (not by colour alone) and threshold, or why there is none. */
  function tip(r: Row, c: { id: string, label: string }, cell: Cell): string {
    if (cell.value === null) return `${c.label} · ${r.head}: no data${cell.reason ? ` (${cell.reason})` : ''}`
    const b = resolvedBands(cell.bands ?? cell.decl?.bands)
    const parts = cell.decl ? fmtStat(cell.value, cell.decl, period, cell.quote) : { n: String(cell.value), u: '' }
    let text = `${c.label} · ${r.head}: ${parts.n}${parts.u ? ` ${parts.u}` : ''}`
    if (cell.band && cell.band !== 'ok') {
      const one = new Set(cell.series.map(x => x.metric)).size === 1
      const t = b && one ? (cell.band === 'bad' ? b.bad : b.warn) : null
      const tp = t !== null && cell.decl ? fmtStat(t, cell.decl, period, cell.quote) : null
      text += ` (${cell.band}${tp ? `, ${b!.worse === 'higher' ? '≥' : '≤'} ${tp.n}${tp.u ? ` ${tp.u}` : ''}` : ''})`
    }
    return text
  }
  const pct = (v: number | null) => `${Math.max(0, Math.min(1, v ?? 0)) * 100}%`
  /** Warn and bad marks on a fill bar, where they fall inside 0..1. */
  const marks = (cell: Cell) => {
    const b = resolvedBands(cell.bands ?? cell.decl?.bands)
    return b ? thresholds(b).filter(([t]) => t > 0 && t < 1) : []
  }
  let expanded = new Set<string>()
  const healthy = (r: Row) => compact && !r.down && r.band !== 'bad' && r.band !== 'warn'
  function toggle(r: Row) {
    if (!healthy(r)) return
    expanded.has(r.key) ? expanded.delete(r.key) : expanded.add(r.key)
    expanded = expanded
  }
</script>

<div class="wrap">
  <table class="mt">
    <thead>
      <tr>
        <th class="rh">{rowLabel}</th>
        {#each shownCols as c (c.id)}<th title={[c.tip, c.proto ? 'Prototype feeder: a local demo patch feeds it' : ''].filter(Boolean).join(' · ') || null} class:tipped={!!c.tip}>{c.label}{#if c.proto}<span class="pf">proto</span>{/if}</th>{/each}
      </tr>
    </thead>
    <tbody>
      {#each shown as r (r.key)}
        <tr class="b-{r.band ?? 'none'}" class:healthy={healthy(r) && !expanded.has(r.key)}>
          <th class="rh" scope="row" on:click={() => toggle(r)}>
            <span class="rh-in">
              <span class="dot" class:st-running={!r.down} class:st-error={r.down}></span>
              <span class="head">{#if r.sub}<span class="sub">{r.sub}/</span>{/if}{r.head}</span>
              {#if healthy(r)}<span class="ok-tag">{expanded.has(r.key) ? 'hide' : 'healthy'}</span>{/if}
            </span>
          </th>
          {#each shownCols as c (c.id)}
            {@const cell = r.cells[c.id]}
            <td data-label={c.label}>
              <button class="cell b-{cell.band ?? 'none'}" disabled={!cell.series.length} on:click={() => open(r, c)} title={tip(r, c, cell)} aria-label={tip(r, c, cell)}>
                {#if bars.includes(c.id) && cell.value !== null}
                  <span class="bar"><span class="fill" style="width: {pct(cell.value)}"></span>{#each marks(cell) as [t, k]}<span class="mark {k}" style="left: {pct(t)}"></span>{/each}</span>
                {:else if sparks.includes(c.id) && cell.value !== null}
                  <span class="sp"><Sparkline points={cell.spark} band={cell.band} height={14} width={48} average={cell.decl?.kind === 'counter' ? 6 : 1} /></span>
                {/if}
                <span class="val"><Value {cell} size="sm" {period} explain /></span>
                {#if cell.band === 'bad' || cell.band === 'warn'}<span class="sr">{cell.band}</span>{/if}
              </button>
            </td>
          {/each}
        </tr>
      {/each}
    </tbody>
  </table>
  {#if hidden > 0 || (fold && all && sorted.length > limit)}
    <button class="more" on:click={() => (all = !all)}>{all ? 'Show fewer' : `Show ${hidden} more, all healthy`}</button>
  {/if}
  {#if quiet.length && rows.length}
    <div class="quiet"><span class="q-k">No data</span>{#each quietText as t}<span class="q-t">{t}</span>{/each}</div>
  {/if}
</div>

<style>
  .sr { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); }
  .wrap { background: var(--surface); border: 1px solid var(--border); border-radius: var(--r); overflow-x: auto; }
  .mt { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
  th {
    text-align: left; padding: var(--s2) var(--s3); white-space: nowrap;
    font-size: var(--fs-label); font-weight: 700; text-transform: uppercase; letter-spacing: .6px; color: var(--text-3);
    border-bottom: 1px solid var(--border);
  }
  thead th:not(.rh) { text-align: right; }
  td { padding: 2px var(--s1); border-bottom: 1px solid var(--border); text-align: right; vertical-align: middle; }
  tbody tr:last-child > * { border-bottom: none; }
  tbody tr:hover { background: color-mix(in srgb, var(--surface-2) 55%, transparent); }
  tbody .rh { text-transform: none; letter-spacing: 0; font-weight: 500; font-size: var(--fs-sm); color: var(--text); padding: 0 var(--s3); width: 1%; }
  .rh-in { display: flex; align-items: center; gap: var(--s2); }
  .dot { width: 6px; height: 6px; animation: none !important; }
  .b-none .dot.st-running, .b-ok .dot.st-running { opacity: .7; }
  .head { font-family: var(--mono); font-size: var(--fs-sm); white-space: nowrap; }
  .sub { color: var(--text-3); }
  tr.b-bad .rh .head { color: var(--red); }
  tr.b-warn .rh .head { color: var(--yellow); }

  .cell {
    display: inline-flex; align-items: center; justify-content: flex-end; gap: var(--s2); min-width: 72px;
    padding: 4px var(--s2); border-radius: var(--r-sm);
    background: none; border: 1px solid transparent; color: inherit; font: inherit; cursor: pointer;
  }
  .cell:hover:not(:disabled) { background: var(--surface-2); border-color: var(--border); }
  .cell:disabled { cursor: default; }
  .cell.b-bad { background: var(--red-dim); }
  .cell.b-warn { background: var(--yellow-dim); }
  .sp { display: block; width: 48px; height: 14px; opacity: .9; }
  .val { min-width: 56px; text-align: right; }
  .bar { position: relative; display: block; width: 40px; height: 4px; border-radius: 2px; background: var(--surface-3); }
  .mark { position: absolute; top: -2px; width: 1px; height: 8px; background: var(--yellow); }
  .mark.bad { background: var(--red); }
  .pf {
    margin-left: 4px; padding: 0 4px; border-radius: 999px; font-size: 9px; letter-spacing: .3px; text-transform: lowercase;
    color: var(--purple, var(--accent)); border: 1px dashed color-mix(in srgb, var(--purple, var(--accent)) 55%, transparent);
  }
  th.tipped { cursor: help; text-decoration: underline dotted; text-underline-offset: 3px; }
  .ok-tag { display: none; }
  /* Desktop rows are one line: a missing value's reason stays in the tooltip. */
  .val :global(.why) { display: none; }
  .fill { display: block; height: 100%; background: var(--blue); border-radius: 2px; }
  .b-warn .fill { background: var(--yellow); }
  .b-bad .fill { background: var(--red); }

  .more {
    display: block; width: 100%; padding: var(--s2); border: none; border-top: 1px solid var(--border);
    background: none; color: var(--text-2); font: inherit; font-size: var(--fs-sm); cursor: pointer;
  }
  .more:hover { color: var(--text); background: var(--surface-2); }
  .quiet {
    display: flex; flex-wrap: wrap; gap: var(--s1) var(--s3); padding: var(--s2) var(--s3);
    border-top: 1px solid var(--border); font-size: var(--fs-sm); color: var(--text-3);
  }
  .q-k { font-size: var(--fs-label); font-weight: 700; text-transform: uppercase; letter-spacing: .6px; padding-top: 1px; }

  /* Phones: one card per row, cells in a two-column grid with their labels. */
  @media (max-width: 720px) {
    .wrap { background: none; border: none; overflow: visible; }
    .mt, .mt tbody { display: block; }
    thead { display: none; }
    tbody tr {
      display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 0;
      background: var(--surface); border: 1px solid var(--border); border-radius: var(--r); margin-bottom: var(--s2);
      overflow: hidden;
    }
    tbody tr:hover { background: var(--surface); }
    .more, .quiet { border: 1px dashed var(--border); border-radius: var(--r); }
    tbody tr.b-bad { border-color: color-mix(in srgb, var(--red) 45%, var(--border)); }
    tbody tr.b-warn { border-color: color-mix(in srgb, var(--yellow) 35%, var(--border)); }
    tbody tr > .rh, tbody tr:last-child > .rh { display: block; width: auto; grid-column: 1 / -1; padding: var(--s2) var(--s3); border-bottom: 1px solid var(--border); }
    td { border: none; padding: 0; text-align: left; }
    td::before {
      content: attr(data-label); display: block; padding: var(--s2) var(--s2) 0;
      font-size: var(--fs-label); font-weight: 600; text-transform: uppercase; letter-spacing: .5px; color: var(--text-3);
    }
    .cell { width: 100%; flex-direction: row-reverse; justify-content: flex-end; min-width: 0; padding: 2px var(--s2) var(--s2); border-radius: 0; }
    .val { min-width: 0; text-align: left; }
    .val :global(.why) { display: block; white-space: normal; font-size: var(--fs-label); }
    .sp { width: 32px; }
    /* Healthy rows (compact tables) are one line: dot, name, "healthy"; tap to see the cells. */
    tbody tr.healthy { display: block; }
    tbody tr.healthy > td { display: none; }
    tbody tr.healthy > .rh { border-bottom: none; }
    .ok-tag { display: inline; margin-left: auto; font-size: var(--fs-label); color: var(--text-3); text-transform: uppercase; letter-spacing: .5px; }
    tbody .rh { cursor: pointer; }
  }
</style>
