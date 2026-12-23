<!-- A task's log, newest line first, in its runs: the newest run is open, an earlier one opens on its heading and
     fetches its lines then. One box filters by text, by level ("error") and by logger, and `-word` leaves lines out
     (`-httpx` hides a logger); it is in the URL. While the
     task runs, new lines come in at the top; once the reader has scrolled into the log they wait behind a count, so
     nothing moves under the eye. A run shows its newest 200 lines and more on request. -->
<script lang="ts">
  import { onMount } from 'svelte'
  import * as api from '$lib/api'
  import { describeError } from '$lib/api'
  import { matches } from '$lib/logs'
  import { attempts, logs } from '$lib/stores'
  import type { LogEntry } from '$lib/types'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import SearchField from '$lib/ui/SearchField.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { fmtLogTs } from '$lib/utils'
  import LogLine from './LogLine.svelte'
  import { hasOlder, runs } from './task'
  import type { Run } from './task'

  /** The task, `process/id` */
  export let key: string
  /** The filter text */
  export let q: string
  /** The task runs, so lines may arrive */
  export let live = false
  /** Changes when the task starts, restarts or ends: the stored lines are read again */
  export let mark = ''

  /** Rows the engine sends per request (its default page) */
  const LIMIT = 500
  /** Lines a run shows at first, and adds with each "Older lines" */
  const PAGE = 200

  let loading = true
  let error = ''
  /** The first request came back full: the engine may hold older lines of the oldest run loaded */
  let more = false
  /** Lines fetched for one run, by its id: older than what the page's own window holds */
  let older: Record<string, LogEntry[]> = {}
  /** How many lines each run shows */
  let caps: Record<string, number> = {}
  /** The runs the reader opened or closed; the newest is open until then */
  let opened: Record<string, boolean> = {}
  /** The run whose older lines are being fetched, and what went wrong for each */
  let fetching = ''
  let failed: Record<string, string> = {}
  /** Runs whose last page came back short: the engine has no older line of them, whatever its record counts */
  let drained: Record<string, boolean> = {}
  let seq = 0

  function split(k: string): [string, string] {
    const i = k.indexOf('/')
    return [k.slice(0, i), k.slice(i + 1)]
  }

  // The stored lines are read again when the task or its run changes.
  let loadedKey = ''
  $: void load(key, mark)

  async function load(k: string, _mark: string) {
    const turn = ++seq
    if (k !== loadedKey) {
      loadedKey = k
      loading = true
      older = {}
      caps = {}
      opened = {}
      failed = {}
      drained = {}
    }
    error = ''
    try {
      const rows = await api.fetchTaskLogs(...split(k))
      if (turn !== seq) return
      logs.set(rows)
      more = rows.length >= LIMIT
    } catch (e) {
      if (turn === seq) error = describeError(e)
    } finally {
      if (turn === seq) loading = false
    }
  }

  /** The lines of a run the engine still holds: the page before its oldest loaded line. */
  async function fetchOlder(r: Run) {
    if (fetching) return
    const turn = seq
    fetching = r.id
    failed = { ...failed, [r.id]: '' }
    try {
      // Newest first: the oldest stored line is the last with a row id.
      const oldest = [...r.rows].reverse().find(e => e.id > 0)?.id
      const rows = await api.fetchTaskLogs(...split(key), { start: r.start, attempt: r.attempt, ...(oldest === undefined ? {} : { before: oldest }) })
      if (turn !== seq) return
      older = { ...older, [r.id]: [...rows, ...(older[r.id] ?? [])] }
      caps = { ...caps, [r.id]: (caps[r.id] ?? PAGE) + (r.rows.length ? PAGE : 0) }
      if (rows.length < LIMIT) drained = { ...drained, [r.id]: true }
    } catch (e) {
      if (turn === seq) failed = { ...failed, [r.id]: describeError(e) }
    } finally {
      fetching = ''
    }
  }

  // ── what shows ─────────────────────────────────────────────────────────────

  /** Every loaded line once, a run's fetched lines before the window's. */
  function merge(extra: Record<string, LogEntry[]>, window: LogEntry[]): LogEntry[] {
    const lines = Object.values(extra).flat()
    if (!lines.length) return window
    const seen = new Set(lines.map(e => e.id))
    return [...lines, ...window.filter(e => e.id === 0 || !seen.has(e.id))]
  }

  $: all = runs(merge(older, $logs), $attempts)
  $: needle = q.trim()

  // New lines show as they come, unless the reader has scrolled into the log: then the lines up to that moment stay
  // as they are and the newer ones are counted, until the reader asks for them.
  let away = false
  let holding = false
  let heldTs = ''
  $: newest = all[0]?.rows[0]?.ts ?? ''
  $: hold(live && away, newest)
  function hold(want: boolean, ts: string) {
    if (want && !holding) {
      holding = true
      heldTs = ts
    } else if (!want && holding) holding = false
  }
  const shows = (e: LogEntry, held: boolean, ts: string, text: string) => (!held || e.ts <= ts) && matches(e, text)
  $: view = all.map(r => ({ run: r, rows: r.rows.filter(e => shows(e, holding, heldTs, needle)) }))
  $: pending = holding ? all.reduce((n, r) => n + r.rows.filter(e => e.ts > heldTs && matches(e, needle)).length, 0) : 0
  // A filter shows the runs it finds something in, open.
  $: shown = needle ? view.filter(v => v.rows.length) : view
  $: several = all.length > 1
  /** With a filter that finds nothing loaded: the newest run the engine still holds older lines of, to look further back */
  $: deeper = needle ? all.find((r, at) => !drained[r.id] && (hasOlder(r) || (more && at === all.length - 1 && !r.info))) ?? null : null
  const isOpen = (r: Run, at: number, toggled: Record<string, boolean>, text: string) => text !== '' || (toggled[r.id] ?? at === 0)

  function toggle(r: Run, at: number) {
    const open = !isOpen(r, at, opened, '')
    opened = { ...opened, [r.id]: open }
    // An earlier run's lines are fetched when it is first opened.
    if (open && r.rows.length === 0 && r.info?.log_count) void fetchOlder(r)
  }

  let list: HTMLElement

  function measure() {
    if (!list) return
    const top = parseFloat(getComputedStyle(list).getPropertyValue('--sticky-top')) || 0
    away = list.getBoundingClientRect().top < top - 2
  }

  onMount(() => {
    let frame = 0
    const onScroll = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(measure)
    }
    addEventListener('scroll', onScroll, { passive: true })
    return () => {
      removeEventListener('scroll', onScroll)
      cancelAnimationFrame(frame)
    }
  })

  /** Show the lines that waited, from the top of the log. */
  function resume() {
    holding = false
    away = false
    list.scrollIntoView({ block: 'start' })
  }

  /** Lines that came in live have no row id yet: each gets one of its own here. */
  const liveIds = new WeakMap<LogEntry, number>()
  let nextLive = 0
  function uid(e: LogEntry): string {
    if (e.id > 0) return `s${e.id}`
    if (!liveIds.has(e)) liveIds.set(e, ++nextLive)
    return `l${liveIds.get(e)}`
  }
</script>

<div class="find"><SearchField bind:value={q} main label="Filter the log: text, a level, a logger; -word leaves lines out" /></div>

<div class="log" bind:this={list}>
  {#if error}
    <ErrorState title="Could not load the log" message={error} busy={loading} on:retry={() => load(key, mark)} />
  {:else if loading}
    <Skeleton rows={8} label="Loading the log" />
  {:else if shown.length === 0 || (!several && shown[0].rows.length === 0 && !hasOlder(shown[0].run))}
    <p class="none">
      {#if needle}No loaded line matches “{needle}”. <button type="button" class="linkbtn" on:click={() => { q = '' }}>Clear</button>
      {:else}No log lines{live ? ' yet' : ''}.{/if}
    </p>
    {#if deeper}
      {#if failed[deeper.id]}<p class="none bad" role="alert">Could not load older lines: {failed[deeper.id]}</p>{/if}
      <button type="button" class="older" aria-busy={fetching === deeper.id} on:click={() => deeper && fetchOlder(deeper)}>Older lines</button>
    {/if}
  {:else}
    {#if pending > 0}
      <button type="button" class="held" on:click={resume}>{pending} new line{pending === 1 ? '' : 's'}</button>
    {/if}
    <div class="lines" role="log" aria-label="Log of {key}, newest first" aria-live="off">
      {#each shown as v, at (v.run.id)}
        {@const r = v.run}
        {@const open = isOpen(r, all.indexOf(r), opened, needle)}
        {@const cap = caps[r.id] ?? PAGE}
        {#if several}
          <button type="button" class="run" aria-expanded={open} disabled={needle !== ''} on:click={() => toggle(r, all.indexOf(r))}>
            <svg class="caret" class:open viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>
            <span class="n">Run {r.n}</span>
            {#if r.info}
              <!-- When it failed, or else when it started. -->
              <span class="at">{#if r.info.error}<span class="bad">failed</span>{/if}{fmtLogTs(r.info.error && r.info.ended_at ? r.info.ended_at : r.info.started_at)}</span>
            {/if}
          </button>
        {/if}
        {#if open}
          {#each v.rows.slice(0, cap) as e (uid(e))}
            <LogLine {e} q={needle} />
          {/each}
          {#if failed[r.id]}
            <p class="none bad" role="alert">Could not load older lines: {failed[r.id]}</p>
          {/if}
          {#if v.rows.length > cap}
            <button type="button" class="older" on:click={() => { caps = { ...caps, [r.id]: cap + PAGE } }}>Older lines</button>
          {:else if !drained[r.id] && (hasOlder(r) || (more && at === shown.length - 1 && !r.info))}
            <button type="button" class="older" aria-busy={fetching === r.id} on:click={() => fetchOlder(r)}>Older lines</button>
          {:else if v.rows.length === 0 && !needle && fetching !== r.id}
            <p class="none">No lines.</p>
          {/if}
        {/if}
      {/each}
    </div>
  {/if}
</div>

<style>
  .find { margin-bottom: 16px; }
  .log { min-width: 0; scroll-margin-top: calc(var(--sticky-top, 0px) + 12px); }
  .lines { border-top: 1px solid var(--border); }
  .none { padding: 14px 8px; border-bottom: 1px solid var(--border-soft); font-size: 13px; color: var(--muted); }
  .log > .none { border-top: 1px solid var(--border); }
  .bad { color: var(--red-text); }

  .run {
    display: flex; align-items: center; gap: 12px; width: 100%; min-height: 36px; padding: 0 8px 0 11px; text-align: left;
    border-bottom: 1px solid var(--border-soft); color: var(--muted); transition: background-color var(--t-fast);
  }
  .run:not(:disabled):hover { background: var(--row-hover); }
  .run:disabled { cursor: default; }
  .run:focus-visible { outline-offset: -2px; }
  .caret { flex: none; fill: none; stroke: var(--accent-text); stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  .caret.open { transform: rotate(90deg); }
  .n { font-family: var(--font-data); font-size: 10.5px; font-weight: 600; letter-spacing: 0.14em; text-transform: uppercase; color: var(--text-soft); }
  .at { margin-left: auto; display: inline-flex; gap: 12px; font-family: var(--font-data); font-size: 12px; font-variant-numeric: tabular-nums; color: var(--muted-2); }

  .older {
    display: flex; align-items: center; gap: 8px; width: 100%; min-height: 36px; padding: 0 8px; text-align: left;
    border-bottom: 1px solid var(--border-soft); font-size: 12.5px; color: var(--muted); transition: background-color var(--t-fast), color var(--t-fast);
  }
  .older:hover { background: var(--row-hover); color: var(--text); }
  .older[aria-busy='true'] { pointer-events: none; }
  .older[aria-busy='true']::before {
    content: ''; width: 10px; height: 10px; border-radius: 50%;
    border: 2px solid currentColor; border-right-color: transparent; animation: spin var(--t-spin) linear infinite;
  }

  /* The new lines that wait: it stays in sight while the log scrolls under it. */
  .held {
    position: sticky; top: calc(var(--sticky-top, 0px) + 8px); z-index: 5; display: flex; align-items: center; justify-content: center;
    width: max-content; height: 32px; margin: 0 auto -32px; padding: 0 14px;
    background: var(--surface); border: 1px solid var(--accent); border-radius: 999px; box-shadow: var(--shadow-pop);
    font-size: 12.5px; font-weight: 500; color: var(--accent-text);
  }

  @media (max-width: 768px) {
    .run, .older { min-height: 44px; padding: 0 4px; }
    .none { padding: 14px 4px; }
    .held { height: 40px; margin-bottom: -40px; padding: 0 16px; font-size: 13.5px; }
  }
</style>
