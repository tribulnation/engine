<!-- The drawer for one metric: its series, a uPlot chart over the range (live windows appended),
     the distribution for histograms, and "What is this?" with the explanation diagram. -->
<script lang="ts">
  import { tick } from 'svelte'
  import { fly, fade } from 'svelte/transition'
  import type { HistoryPoint, MetricHistory, SeriesSummary } from '$lib/metrics'
  import {
    RANGES, appendWindows, appendsLive, declLookup, diagramOf, fmtRate, fmtStat, fmtValue, headline, rangeBounds, statLabel, taskOf,
  } from '$lib/metricsData'
  import { cellOf, seriesLabel } from '$lib/metricsTables'
  import { liveWindows, loadHistory, metricsRange, metricsSummary, openMetric } from '$lib/metricsStore'
  import Markdown from '../Markdown.svelte'
  import Diagram from './diagrams/Diagram.svelte'
  import { reducedMotion } from './diagrams/motion'
  import UChart from './UChart.svelte'
  import Value from './Value.svelte'

  $: state = $openMetric
  $: lookup = $metricsSummary ? declLookup($metricsSummary.defs) : null
  // Follow the summary so the headline stays live.
  $: list = state ? state.series.map(s => $metricsSummary?.series.find(x => x.id === s.id) ?? s) : []
  $: s = list[state?.index ?? 0] as SeriesSummary | undefined
  $: found = s && lookup ? lookup(s) : null
  // The definition with this series' resolved bands and range (per-instance values from its task's params).
  $: decl = found?.decl && s ? { ...found.decl, bands: s.bands ?? found.decl.bands, range: s.range ?? found.decl.range } : null
  $: proto = !!decl?.prototype
  // abs bands compare |value|: diagrams draw the magnitude.
  $: dvalue = s && s.value !== null && decl?.bands?.abs ? Math.abs(s.value) : s?.value ?? null
  $: origin = !decl ? '' : decl.group === 'plugin' ? `plug-in · ${decl.owner ?? decl.id.split(':')[0]}` : decl.group === 'std' ? 'std' : 'built-in'
  $: cell = s && decl ? cellOf([s], decl) : null
  $: multiMetric = new Set(list.map(x => x.metric)).size > 1

  let hist: MetricHistory | null = null
  let points: HistoryPoint[] = []
  let loading = false
  let error = ''
  let reqId = 0

  // Load once per series and range: the summary replaces `s` on every live frame.
  let loadedKey = ''
  $: wantKey = s && decl ? `${s.id}|${$metricsRange}` : ''
  $: if (s && wantKey && wantKey !== loadedKey) { loadedKey = wantKey; load(s, $metricsRange) }
  $: if (!state) { loadedKey = ''; hist = null; points = [] }
  async function load(x: SeriesSummary, range: typeof $metricsRange) {
    const id = ++reqId
    const [from, to] = rangeBounds(range, Date.now() / 1000)
    loading = true
    error = ''
    try {
      const h = await loadHistory(x, from, to)
      if (id !== reqId) return
      hist = h
      points = h.points
    } catch (e) {
      if (id !== reqId) return
      hist = null
      points = []
      error = e instanceof Error ? e.message : String(e)
    } finally {
      if (id === reqId) loading = false
    }
  }

  // Live: fold each frame's windows into the chart (closed windows only for counters).
  $: if ($liveWindows && hist && s && decl && appendsLive($metricsRange)) {
    if (hist.step === 10) points = appendWindows(points, $liveWindows.rows, s.id, rangeBounds($metricsRange, $liveWindows.now)[0], decl.kind === 'counter')
  }

  $: lastQ = [...points].reverse().find(p => p[6] !== null)
  $: quantiles = lastQ && lastQ[6] !== null && lastQ[7] !== null && lastQ[8] !== null ? { p50: lastQ[6], p90: lastQ[7], p99: lastQ[8] } : null
  $: rangeLabel = RANGES.find(r => r.id === $metricsRange)?.id === 'live' ? 'the last 15 minutes' : `the last ${$metricsRange}`
  $: bandText = decl?.bands ? `${decl.bands.abs ? '|' : ''}${statLabel(decl.bands.on) || (decl.bands.on === 'rate' ? 'rate' : 'value')}${decl.bands.abs ? '|' : ''} ${decl.bands.worse === 'higher' ? '≥' : '≤'}` : ''
  $: fmtBand = (v: number | null) => v === null ? '—' : decl?.bands?.on === 'rate' ? `${+(v * 3600).toPrecision(3)}/h` : fmtValue(v, decl?.unit ?? 'count', s?.quote)
  $: every = s?.every ?? decl?.every ?? null

  /** A series among the drawer's: its metric when they differ, else its label, with the task where labels repeat. */
  function label(x: SeriesSummary): string {
    if (multiMetric) return `${x.metric.replace(/^venue\./, '')} · ${x.task ?? x.host}`
    if (x.extra && !x.market && !x.account) {
      // A breakdown series: its reason, with the task when several tasks share it.
      const tasks = new Set(list.map(y => y.task)).size
      return tasks > 1 && x.task ? `${x.extra} · ${x.task.slice(x.task.indexOf('/') + 1)}` : x.extra
    }
    const l = seriesLabel(x, list)
    return list.filter(y => seriesLabel(y, list) === l).length > 1 ? `${l} · ${x.task ?? x.host}` : l
  }
  function close() { openMetric.set(null) }
  const dur = reducedMotion() ? 0 : 220

  // Focus: the close button on open, Tab kept inside, back to the opener on close.
  let drawer: HTMLElement | null = null
  let closeBtn: HTMLButtonElement | null = null
  let opener: HTMLElement | null = null
  let wasOpen = false
  $: isOpen = !!(state && s)
  $: if (isOpen !== wasOpen) {
    wasOpen = isOpen
    if (isOpen) {
      opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
      tick().then(() => closeBtn?.focus())
    } else {
      opener?.focus()
      opener = null
    }
  }
  function trap(e: KeyboardEvent) {
    if (e.key !== 'Tab' || !drawer) return
    const els = [...drawer.querySelectorAll<HTMLElement>('button, [href], select, input, [tabindex]:not([tabindex="-1"])')].filter(el => !el.hasAttribute('disabled'))
    if (!els.length) return
    const first = els[0], last = els[els.length - 1]
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus() }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus() }
    else if (!drawer.contains(document.activeElement)) { e.preventDefault(); first.focus() }
  }
</script>

<svelte:window on:keydown={e => { if (e.key === 'Escape' && state) close(); else if (state) trap(e) }} />

{#if state && s}
  <div class="scrim" on:click={close} on:keydown={() => {}} role="presentation" transition:fade={{ duration: dur }}></div>
  <aside class="drawer" role="dialog" aria-modal="true" aria-label={s.metric} bind:this={drawer} transition:fly={{ x: 40, duration: dur }}>
    <header class="hdr">
      <div class="title">
        <span class="name">{decl?.name ?? s.metric}</span>
        {#if origin}<span class="chip">{origin}</span>{/if}
        {#if proto}<span class="proto" title="Declared or fed by a local demo patch, not shipped strategy code">{decl?.group === 'std' ? 'prototype feeder: a local demo patch feeds it' : 'prototype declaration: a local demo patch declares it'}</span>{/if}
      </div>
      <button class="btn ghost icon" bind:this={closeBtn} on:click={close} aria-label="Close">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18" /></svg>
      </button>
    </header>

    <div class="body">
      {#if list.length > 1}
        <div class="pick" role="tablist">
          {#each list as x, i (x.id)}
            <button class="opt b-{x.band ?? 'none'}" class:on={i === state.index} role="tab" aria-selected={i === state.index} on:click={() => openMetric.set({ ...state, index: i })}>
              {#if x.band === 'bad' || x.band === 'warn'}<span class="bd"></span>{/if}{label(x)}
            </button>
          {/each}
        </div>
      {/if}

      {#if decl && cell}
        <div class="head">
          <div class="big">
            <Value {cell} size="lg" explain />
            <span class="stat">{statLabel(headline(decl)) || (headline(decl) === 'rate' ? 'rate' : 'last')}</span>
          </div>
          <dl class="meta">
            {#if taskOf(s)}<dt>task</dt><dd>{taskOf(s)}</dd>{:else}<dt>host</dt><dd>{s.host}</dd>{/if}
            {#if s.account}<dt>account</dt><dd>{s.account}</dd>{/if}
            {#if s.market}<dt>market</dt><dd>{s.market}</dd>{/if}
            {#if s.extra && decl.extra}<dt>{decl.extra.name}</dt><dd>{s.extra}</dd>{/if}
            {#if s.quote}<dt>quote</dt><dd>{s.quote}</dd>{/if}
            {#if decl.bands && (decl.bands.warn !== null || decl.bands.bad !== null)}<dt>bands</dt><dd>{bandText}{#if decl.bands.warn !== null} <span class="w">{fmtBand(decl.bands.warn)}</span> warn{/if}{#if decl.bands.warn !== null && decl.bands.bad !== null} ·{/if}{#if decl.bands.bad !== null} <span class="bad">{fmtBand(decl.bands.bad)}</span> bad{/if}{#if decl.per_instance}<span class="pi" title="Resolved from this task's params">&nbsp;· from params</span>{/if}</dd>{/if}
            {#if decl.kind === 'histogram' && s.range}<dt>range</dt><dd>{fmtValue(s.range[0], decl.unit)} … {fmtValue(s.range[1], decl.unit)}</dd>{/if}
            {#if every}<dt>every</dt><dd>{fmtValue(every, 's')}{#if s.flag === 'stale'} · <span class="w">stale</span>{/if}</dd>{/if}
            {#if s.flag === 'capped'}<dt>capped</dt><dd class="w">label sets dropped lately</dd>{/if}
          </dl>
        </div>

        <div class="ranges" role="radiogroup" aria-label="Range">
          {#each RANGES as r (r.id)}
            <button class="rg" class:on={$metricsRange === r.id} role="radio" aria-checked={$metricsRange === r.id} on:click={() => metricsRange.set(r.id)}>{r.label}</button>
          {/each}
          <span class="spacer"></span>
          {#if hist}<span class="step mono">{hist.step >= 60 ? `${hist.step / 60} min` : `${hist.step} s`} windows</span>{/if}
        </div>

        <section class="chart" class:loading>
          {#if error}
            <div class="note err">Could not load the history: {error}</div>
          {:else if hist && !points.length}
            <div class="note">No data in {rangeLabel}{cell.reason ? `: ${cell.reason}` : ''}.</div>
          {:else if hist}
            {#key `${s.id}|${decl.kind}`}<UChart {decl} {points} step={hist.step} from={hist.from} to={hist.to} />{/key}
          {:else}
            <div class="note">Loading…</div>
          {/if}
        </section>

        {#if decl.kind === 'histogram' && hist?.buckets && points.length && diagramOf(decl)?.template !== 'histogram'}
          <section class="sec">
            <h3 class="label">Distribution over {rangeLabel}</h3>
            <Diagram {decl} value={dvalue} buckets={hist.buckets} force="histogram" caption={false} />
          </section>
        {/if}

        <section class="sec explain">
          <h3 class="label">What is this?</h3>
          {#if decl.explain}
            {#if decl.explain.text}<div class="text"><Markdown content={decl.explain.text} /></div>{/if}
            {#if decl.explain.formula}<pre class="formula">{decl.explain.formula}</pre>{/if}
            {#if decl.explain.example !== null}
              <p class="example">Example: <span class="mono">{headline(decl) === 'rate' ? `${fmtRate(decl.explain.example, decl.unit, undefined, s.quote).n}${fmtRate(decl.explain.example, decl.unit, undefined, s.quote).u}` : fmtStat(decl.explain.example, decl, undefined, s.quote).n + (fmtStat(decl.explain.example, decl, undefined, s.quote).u ? ` ${fmtStat(decl.explain.example, decl, undefined, s.quote).u}` : '')}</span></p>
            {/if}
            <div class="figure"><Diagram {decl} value={dvalue} {quantiles} buckets={hist?.buckets ?? null} /></div>
          {:else}
            <p class="text muted">No explanation declared.</p>
          {/if}
        </section>
      {:else}
        <div class="note">Unknown metric <span class="mono">{s.metric}</span>: no definition was sent for it.</div>
      {/if}
    </div>
  </aside>
{/if}

<style>
  .scrim { position: fixed; inset: 0; z-index: 180; background: var(--overlay); }
  .drawer {
    position: fixed; top: 0; right: 0; bottom: 0; z-index: 190;
    width: min(600px, 100vw); display: flex; flex-direction: column;
    background: var(--surface); border-left: 1px solid var(--border); box-shadow: var(--shadow);
  }
  .hdr { display: flex; align-items: center; gap: var(--s2); padding: var(--s3) var(--s4) var(--s3) var(--s5); border-bottom: 1px solid var(--border); }
  .title { flex: 1; display: flex; align-items: center; gap: var(--s1) var(--s2); min-width: 0; flex-wrap: wrap; }
  .name { font-family: var(--mono); font-size: var(--fs-lg); font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
  .body { flex: 1; overflow-y: auto; padding: var(--s4) var(--s5) var(--s6); display: flex; flex-direction: column; gap: var(--s4); }

  .pick { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .opt {
    display: inline-flex; align-items: center; gap: 6px; height: 26px; padding: 0 var(--s2);
    border-radius: var(--r-sm); border: 1px solid var(--border); background: transparent; color: var(--text-2);
    font-family: var(--mono); font-size: var(--fs-label); cursor: pointer;
  }
  .opt:hover { color: var(--text); border-color: var(--border-strong); }
  .opt.on { background: var(--surface-2); color: var(--text); border-color: var(--border-strong); }
  .bd { width: 6px; height: 6px; border-radius: 50%; background: var(--yellow); }
  .opt.b-bad .bd { background: var(--red); }

  .head { display: flex; align-items: flex-end; justify-content: space-between; gap: var(--s4); flex-wrap: wrap; }
  .big { display: flex; align-items: baseline; gap: var(--s2); }
  .big :global(.v.lg) { font-size: 30px; }
  .stat { font-family: var(--mono); font-size: var(--fs-sm); color: var(--text-3); }
  .meta { display: grid; grid-template-columns: auto auto; gap: 1px var(--s3); font-size: var(--fs-sm); }
  .meta dt { color: var(--text-3); text-align: right; }
  .meta dd { font-family: var(--mono); color: var(--text-2); }
  .meta .w { color: var(--yellow); }
  .meta .bad { color: var(--red); }
  .meta .pi { color: var(--text-3); font-family: inherit; }
  .proto {
    cursor: help; font-size: var(--fs-label); font-weight: 600; color: var(--purple); white-space: nowrap;
    padding: 1px 7px; border-radius: 999px; border: 1px dashed color-mix(in srgb, var(--purple) 55%, transparent);
  }

  .ranges { display: flex; align-items: center; gap: 2px; }
  .rg {
    height: 24px; padding: 0 var(--s2); border-radius: var(--r-sm); border: none; background: none;
    color: var(--text-3); font-size: var(--fs-sm); font-weight: 500; cursor: pointer;
  }
  .rg:hover { color: var(--text); }
  .rg.on { background: var(--surface-2); color: var(--text); }
  .step { font-size: var(--fs-label); color: var(--text-3); }

  .chart { min-height: 250px; transition: opacity .2s; }
  .chart.loading { opacity: .55; }
  .note { padding: var(--s6) var(--s3); text-align: center; color: var(--text-3); font-size: var(--fs-sm); }
  .note.err { color: var(--red); }

  .sec { display: flex; flex-direction: column; gap: var(--s2); }
  .explain { padding: var(--s4); border-radius: var(--r); background: var(--bg); border: 1px solid var(--border); }
  .text { font-size: var(--fs-md); color: var(--text-2); line-height: 1.6; max-width: 62ch; }
  .formula {
    font-family: var(--mono); font-size: var(--fs-sm); color: var(--text);
    padding: var(--s2) var(--s3); border-radius: var(--r-sm); background: var(--surface-2); white-space: pre-wrap;
  }
  .example { font-size: var(--fs-sm); color: var(--text-3); }
  .example .mono { color: var(--text-2); }
  .figure { margin-top: var(--s2); padding-top: var(--s3); border-top: 1px dashed var(--border); }

  @media (max-width: 720px) {
    .drawer { top: auto; left: 0; width: 100%; height: 92dvh; border-left: none; border-top: 1px solid var(--border); border-radius: 12px 12px 0 0; z-index: 210; }
    .scrim { z-index: 205; }
    .hdr { padding-left: var(--s4); }
    .body { padding: var(--s3) var(--s4) var(--s6); }
    .meta { grid-template-columns: auto 1fr; }
    .meta dt { text-align: left; }
  }
</style>
