<!-- Activity: who changed what, and when, one line each under its day, newest first. It is the engine's stored
     history with what the engine did on its own since the page opened. `?q=` is the search. A line that arrives
     while the reader is in the list waits behind "n new" instead of moving what they read. -->
<script lang="ts">
  import { onDestroy } from 'svelte'
  import { activityRows, history } from '$lib/activity'
  import type { ActivityRow } from '$lib/activity'
  import { AUDIT_LIMIT, describeError, fetchAudit } from '$lib/api'
  import { arrivals, byDay, search, withOlder } from '$lib/pages/activity/rows'
  import { stackHref, taskHref } from '$lib/routes'
  import { controlFeed } from '$lib/stores'
  import type { StoredAction } from '$lib/types'
  import Empty from '$lib/ui/Empty.svelte'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import Head from '$lib/ui/Head.svelte'
  import SearchField from '$lib/ui/SearchField.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { T, popIn, popOut } from '$lib/ui/motion'
  import { queryParam } from '$lib/url'

  const q = queryParam('q', '')

  let retrying = false
  async function retry() {
    retrying = true
    await history.reload()
    retrying = false
  }

  // ── older entries: the engine answers the newest `limit`, so going back is asking for more ──
  let older: StoredAction[] = []
  let limit = AUDIT_LIMIT
  let loadingOlder = false
  let olderError = ''
  /** Whether the engine may hold more than what is loaded: its last answer was as long as asked for. */
  $: more = Math.max($history.entries?.length ?? 0, older.length) >= limit

  async function loadOlder() {
    loadingOlder = true
    olderError = ''
    try {
      older = await fetchAudit(limit * 4)
      limit *= 4
    } catch (e) {
      olderError = describeError(e)
    } finally {
      loadingOlder = false
    }
  }

  // ── rows on screen: the latest, except what arrived while the user is in the list ──
  $: latest = activityRows(withOlder($history.entries ?? [], older), $controlFeed)
  let shown: ActivityRow[] = []
  let started = false
  let fresh: ReadonlySet<string> = new Set()
  let freshTimer: ReturnType<typeof setTimeout> | undefined
  let list: HTMLElement | undefined
  let scrollY = 0

  $: take(latest, $history.entries !== null)
  // Back at the top, what waited comes in.
  $: if (scrollY <= 4) take(latest, started)
  $: waiting = arrivals(shown, latest).length

  /** Whether the user is in the list: scrolled into it, pointing at it, or with the keyboard's focus in it. */
  function reading(): boolean {
    return scrollY > 4 || !!list?.matches(':hover, :focus-within')
  }

  /** Put `rows` on screen. Rows newer than the top one wait while the user reads; otherwise they are highlighted once. */
  function take(rows: ActivityRow[], loaded: boolean, hold = reading()) {
    if (!loaded) return
    const top = shown[0]?.ts ?? ''
    const news = started ? arrivals(shown, rows).filter(r => r.ts > top) : []
    started = true
    if (news.length && hold) {
      const wait = new Set(news.map(r => r.id))
      shown = rows.filter(r => !wait.has(r.id))
      return
    }
    if (news.length) {
      fresh = new Set(news.map(r => r.id))
      clearTimeout(freshTimer)
      freshTimer = setTimeout(() => { fresh = new Set() }, T.flash)
    }
    shown = rows
  }

  function showWaiting() {
    take(latest, true, false)
    scrollTo({ top: 0 })
  }

  onDestroy(() => clearTimeout(freshTimer))

  $: rows = search(shown, $q)
  $: days = byDay(rows, new Date())
  const cut = (r: ActivityRow) => r.kind === 'task' ? r.name.indexOf('/') + 1 : 0
</script>

<svelte:head><title>Activity · Engine</title></svelte:head>
<svelte:window bind:scrollY />

<Head bare>Activity</Head>

<div class="tools"><SearchField bind:value={$q} main label="Filter the activity" /></div>

{#if $history.error}
  <div class="part">
    <ErrorState title="Could not load the activity" message={$history.error} busy={retrying} on:retry={retry} />
  </div>
{/if}

{#if $history.entries === null}
  {#if !$history.error}<Skeleton rows={6} label="Loading the activity" />{/if}
{:else if shown.length === 0 && !waiting}
  <Empty title="Nothing has been done yet" icon="clock-counter-clockwise" />
{:else}
  <div class="hold" aria-live="polite">
    {#if waiting}
      <button class="news" on:click={showWaiting} in:popIn out:popOut>{waiting} new {waiting === 1 ? 'action' : 'actions'}</button>
    {/if}
  </div>

  {#if rows.length === 0}
    <Empty title="No action matches “{$q.trim()}”" icon="magnifying-glass">
      <svelte:fragment slot="actions">
        <button class="btn" on:click={() => { $q = '' }}>Clear</button>
        {#if more}<button class="btn" aria-busy={loadingOlder} on:click={loadOlder}>Load older</button>{/if}
      </svelte:fragment>
    </Empty>
  {:else}
    <!-- svelte-ignore a11y-no-static-element-interactions -->
    <div class="acts" role="list" aria-label="Activity" bind:this={list} on:mouseleave={() => take(latest, true)} on:focusout={() => take(latest, true)}>
      {#each days as d (d.day)}
        <div class="day" role="presentation">{d.day}</div>
        {#each d.rows as r (r.id)}
          <p class="act" class:value-changed={fresh.has(r.id)} role="listitem">
            <time datetime={r.ts} title={new Date(r.ts).toLocaleString('en', { hour12: false })}>{new Date(r.ts).toLocaleTimeString('en', { hour12: false })}</time>
            <span class="what"><span class="who">{r.actor}</span> {r.verb} <a href={r.kind === 'task' ? taskHref(r.name) : stackHref(r.name)}><span class="p">{r.name.slice(0, cut(r))}</span>{r.name.slice(cut(r))}</a>{#if r.note}<span class="note" class:bad={r.tone === 'bad'}>{r.note}</span>{/if}</span>
          </p>
        {/each}
      {/each}
    </div>
    {#if more}<p class="older"><button class="btn" aria-busy={loadingOlder} on:click={loadOlder}>Load older</button></p>{/if}
  {/if}
  {#if olderError}<p class="failed" role="alert">Could not load older actions: {olderError}</p>{/if}
{/if}

<style>
  .tools { display: flex; margin: 24px 0 16px; }
  .part { margin-bottom: 16px; }
  /* Takes no room, so the list does not move when the button comes or goes; it stays in view while the page scrolls. */
  .hold { position: sticky; top: calc(var(--sticky-top, 0px) + 12px); z-index: 5; height: 0; display: flex; justify-content: center; }
  .news {
    height: 32px; padding: 0 14px; white-space: nowrap; border-radius: 999px; background: var(--accent); color: var(--accent-ink);
    font-size: 12.5px; font-weight: 600; box-shadow: var(--shadow-pop);
  }
  .acts { border-top: 1px solid var(--border); }
  .day { padding: 18px 8px 8px; border-bottom: 1px solid var(--border-soft); font-size: 12.5px; color: var(--muted-2); }
  .day:first-child { padding-top: 10px; }
  .act {
    display: grid; grid-template-columns: 68px minmax(0, 1fr); column-gap: 12px; padding: 8px 8px 7px; line-height: 22px;
    border-bottom: 1px solid var(--border-soft); font-size: 13px; color: var(--muted);
  }
  time { font-family: var(--font-data); font-size: 12px; font-variant-numeric: tabular-nums; color: var(--muted-2); }
  .what { min-width: 0; overflow-wrap: anywhere; }
  .who { color: var(--text); }
  a { font-family: var(--font-data); font-weight: 600; color: var(--text); }
  a .p { font-weight: 400; color: var(--muted); }
  a:hover { color: var(--accent-text); }
  .note { color: var(--muted-2); }
  .note::before { content: ' · '; }
  .note.bad { color: var(--red-text); }
  .older { margin-top: 16px; }
  .failed { margin-top: 8px; font-size: 12.5px; color: var(--red-text); overflow-wrap: anywhere; }
  @media (max-width: 768px) {
    .tools { margin-top: 20px; }
    .act { grid-template-columns: 62px minmax(0, 1fr); column-gap: 10px; padding: 12px 4px 11px; }
    .day { padding-left: 4px; }
    .news { height: 40px; }
    /* A name is a target for a thumb, without making its line taller. */
    a { display: inline-block; padding: 9px 0; margin: -9px 0; min-width: 40px; }
    .note { display: block; }
    .note::before { content: none; }
  }
</style>
