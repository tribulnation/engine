<!-- One metric card: headline value and sparkline, or small multiples per label. Opens the drawer. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import type { SeriesSummary } from '$lib/metrics'
  import { headline, periodOf, statLabel } from '$lib/metricsData'
  import { GAP_LABEL, GAP_TIP, leadIndex } from '$lib/metricsTables'
  import type { Card } from '$lib/metricsTables'
  import Sparkline from './Sparkline.svelte'
  import Value from './Value.svelte'

  export let card: Card

  /** Declared or fed by a class a local demo patch marks (`prototype` on the definition) */
  $: prototype = !!card.decl.prototype

  const dispatch = createEventDispatcher<{ open: { title: string, series: SeriesSummary[], index: number } }>()

  $: stat = statLabel(headline(card.decl))
  $: series = card.multiples.length ? card.multiples.flatMap(m => m.cell.series) : card.total.series
  $: band = card.total.band
  $: avg = card.decl.kind === 'counter' ? 6 : 1
  $: clickable = !card.error && series.length > 0
  $: flag = card.total.flag ?? (card.multiples.some(m => m.cell.flag === 'capped') ? 'capped' : null)
  // One period for all multiples of a rate, from the largest, so rows compare at a glance.
  $: period = headline(card.decl) === 'rate' && card.multiples.length
    ? periodOf(Math.max(0, ...card.multiples.map(m => Math.abs(m.cell.value ?? 0))))
    : undefined

  function open(i = 0) {
    if (clickable) dispatch('open', { title: card.title, series, index: i })
  }
  function indexOf(m: Card['multiples'][number]): number {
    const s = m.cell.series[leadIndex(m.cell.series)]
    return s ? Math.max(0, series.indexOf(s)) : 0
  }
</script>

<article class="card b-{band ?? 'none'}" class:wide={card.multiples.length > 0} class:clickable class:quiet={card.total.value === null && !card.multiples.length}>
  <button class="hit" disabled={!clickable} on:click={() => open()} aria-label="Open {card.title}" title={prototype ? 'Prototype: declared or fed by a local demo patch, not shipped strategy code' : null}></button>
  <header class="top">
    <span class="name">{card.title}</span>
    {#if stat}<span class="stat">{stat}</span>{/if}
    <span class="spacer"></span>
    {#if flag === 'capped'}<span class="mark" title="Label sets beyond the cap were dropped in the last minute: some series are missing">capped</span>{/if}
    {#if flag === 'stale'}<span class="mark" title="Not set for over 3 × its interval: the last value is shown, greyed">stale</span>{/if}
    {#if band === 'bad' || band === 'warn'}<span class="flag">{band}</span>{/if}
  </header>
  {#if prototype || card.breakdown}
    <div class="tags">
      {#if card.breakdown}<span class="by">by {card.breakdown}{#if card.decl.kind === 'gauge' && card.decl.unit === 'bool'}&nbsp;· share of time{/if}</span>{/if}
      {#if prototype}<span class="proto">{card.origin === 'std' ? 'prototype feeder' : 'prototype declaration'}</span>{/if}
    </div>
  {/if}

  {#if card.error}
    <div class="err">This card failed to render: <span class="mono">{card.error}</span></div>
  {:else if card.multiples.length}
    <div class="multi">
      {#each card.multiples as m (m.label)}
        <button class="row" disabled={m.cell.value === null && !m.cell.series.length} on:click|stopPropagation={() => open(indexOf(m))}>
          <span class="lbl" class:gap={m.label === GAP_LABEL} title={m.label === GAP_LABEL ? GAP_TIP : m.label}>{m.label}</span>
          <span class="mini"><Sparkline points={m.cell.spark} band={m.cell.band} height={18} average={avg} /></span>
          <span class="val"><Value cell={m.cell} size="sm" {period} /></span>
        </button>
      {/each}
    </div>
  {:else}
    <div class="body">
      <Value cell={card.total} size="lg" explain />
    </div>
    {#if card.total.value !== null}
      <div class="sp"><Sparkline points={card.total.spark} band={card.total.band} height={30} average={avg} /></div>
    {/if}
  {/if}
</article>

<style>
  .card {
    position: relative; display: flex; flex-direction: column; gap: var(--s2);
    min-height: 116px; padding: var(--s3) var(--s3) var(--s2);
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--r);
    transition: border-color .15s, background .15s;
  }
  .card.clickable:hover { border-color: var(--border-strong); }
  .card.clickable:hover .name { color: var(--text); }
  .card.b-warn { border-color: color-mix(in srgb, var(--yellow) 35%, var(--border)); }
  .card.b-bad { border-color: color-mix(in srgb, var(--red) 45%, var(--border)); background: linear-gradient(var(--red-dim), transparent 70%), var(--surface); }
  .card.quiet { background: transparent; border-style: dashed; }

  .hit { position: absolute; inset: 0; background: none; border: none; border-radius: inherit; cursor: pointer; }
  .hit:disabled { cursor: default; }
  .top, .body, .sp, .err, .by { pointer-events: none; position: relative; }

  .top { display: flex; align-items: center; gap: 6px; min-width: 0; }
  .name { font-size: var(--fs-sm); font-weight: 600; color: var(--text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .stat {
    font-family: var(--mono); font-size: var(--fs-label); color: var(--text-3);
    padding: 0 5px; border-radius: var(--r-sm); background: var(--surface-2);
  }
  .flag {
    font-size: var(--fs-label); font-weight: 700; text-transform: uppercase; letter-spacing: .5px;
    color: var(--yellow); padding: 0 6px; border-radius: 999px; background: var(--yellow-dim);
  }
  .b-bad .flag { color: var(--red); background: var(--red-dim); }
  .mark {
    font-size: var(--fs-label); font-weight: 600; color: var(--text-3);
    padding: 0 6px; border-radius: 999px; border: 1px solid var(--border);
  }
  /* Clicks fall through to the card's hit area: the drawer header explains the badge. */
  .tags { pointer-events: none; position: relative; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: -4px; }
  .by { font-size: var(--fs-label); color: var(--text-3); }
  .proto {
    font-size: var(--fs-label); font-weight: 600; letter-spacing: .2px; color: var(--purple, var(--accent));
    padding: 0 6px; border-radius: 999px; border: 1px dashed color-mix(in srgb, var(--purple, var(--accent)) 55%, transparent);
  }

  .body { flex: 1; display: flex; flex-direction: column; justify-content: flex-end; }
  .sp { height: 30px; margin: 0 calc(-1 * var(--s1)); }

  .multi { display: flex; flex-direction: column; position: relative; margin: 0 calc(-1 * var(--s2)); }
  .row {
    display: grid; grid-template-columns: minmax(44px, auto) 1fr auto; align-items: center; gap: var(--s3);
    padding: 3px var(--s2); border-radius: var(--r-sm);
    background: none; border: none; color: inherit; cursor: pointer; text-align: left; font: inherit;
  }
  .row:hover:not(:disabled) { background: var(--surface-2); }
  .row:disabled { cursor: default; }
  .lbl { font-family: var(--mono); font-size: var(--fs-label); color: var(--text-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
  .mini { height: 18px; min-width: 40px; }
  .lbl.gap { font-style: italic; }
  .val { text-align: right; min-width: 64px; }

  .err { font-size: var(--fs-sm); color: var(--red); }
</style>
