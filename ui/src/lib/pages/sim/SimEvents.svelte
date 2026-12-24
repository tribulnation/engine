<!-- Sim, Events: everything that happened on the simulated venue, newest first. `?type=`, `?market=` and `?q=` hold the
     filters. The log follows the venue while the page is at its top; scrolled into it, pointing at it or paused, the
     rows stay where they are and what arrives waits behind "n new". -->
<script lang="ts">
  import * as api from '$lib/api'
  import { fmtAt, simEvents, simInfo, simSkipped, simState } from '$lib/sim'
  import { mock } from '$lib/stores'
  import type { EventData } from '$lib/sim'
  import Empty from '$lib/ui/Empty.svelte'
  import Icon from '$lib/ui/Icon.svelte'
  import Menu from '$lib/ui/Menu.svelte'
  import SearchField from '$lib/ui/SearchField.svelte'
  import { popIn, popOut } from '$lib/ui/motion'
  import { queryParam } from '$lib/url'
  import { fmtLogTs } from '$lib/utils'
  import { EVENT_GROUPS, eventKind, eventMarket, eventText, matchingEvents, withOlderEvents } from './events'

  /** Rows drawn at first, and added by "Show more" */
  const PAGE = 200
  /** Events asked of the engine by "Load older" */
  const OLDER = 1000
  const TYPES = [{ id: '', label: 'All' }, ...EVENT_GROUPS.map(g => ({ id: g.id, label: g.label }))]

  const type = queryParam('type', '', ['', ...EVENT_GROUPS.map(g => g.id)])
  const market = queryParam('market', '')
  const q = queryParam('q', '')

  /** Events from before what the feed keeps, fetched for the filter in `olderFor` */
  let older: EventData[] = []
  let olderFor = ''
  /** The engine has nothing older for this filter */
  let reachedStart = false
  let loading = false
  let error = ''

  let limit = PAGE
  let paused = false
  let pointing = false
  let scrollY = 0
  /** The `seq` of the newest event on screen */
  let seen = -1

  $: markets = $simState?.markets.map(m => m.id) ?? []
  $: filter = `${$type}|${$market}`
  $: if (filter !== olderFor) forget(filter)
  $: all = withOlderEvents(older, $simEvents)
  $: newest = all.length ? all[all.length - 1].seq : -1
  $: held = paused || pointing || scrollY > 4
  $: if (!held || seen < 0) seen = newest
  $: found = matchingEvents(all, { group: $type, market: $market, q: $q })
  $: waiting = held ? countNewer(found, seen) : 0
  $: rows = found.slice(waiting, waiting + limit)
  $: total = found.length - waiting
  $: filtered = !!($type || $market || $q)
  /** Whether the engine may hold events from before the oldest one loaded. */
  $: more = !reachedStart && all.length > 0 && all[0].seq > 0

  function forget(key: string) {
    older = []
    olderFor = key
    reachedStart = false
    limit = PAGE
    error = ''
  }

  /** How many of `events` (newest first) are newer than `seq`. */
  function countNewer(events: EventData[], seq: number): number {
    let n = 0
    while (n < events.length && events[n].seq > seq) n++
    return n
  }

  function showWaiting() {
    paused = false
    seen = newest
    scrollTo({ top: 0 })
  }

  async function loadOlder() {
    loading = true
    error = ''
    const asked = filter
    try {
      const got = await api.fetchSimEvents({
        before: all[0].seq, limit: OLDER, market: $market || undefined, type: EVENT_GROUPS.find(g => g.id === $type)?.types,
      })
      if (asked !== filter) return
      older = [...got, ...older]
      reachedStart = got.length < OLDER
      limit += PAGE
    } catch (e) {
      error = api.describeError(e)
    } finally {
      loading = false
    }
  }

  function clear() {
    $type = ''
    $market = ''
    $q = ''
  }

</script>

<svelte:window bind:scrollY />

<div class="toolbar">
  <SearchField bind:value={$q} main label="Search the events: an order, a reason, a task" />
  <Menu label="Kind of event" text="Kind: {TYPES.find(t => t.id === $type)?.label.toLowerCase() ?? 'all'}" items={TYPES.map(t => ({ ...t, checked: $type === t.id }))} on:select={e => { $type = e.detail }} />
  <Menu
    label="Market" text="Market: {$market || 'all'}"
    items={[{ id: '', label: 'All markets', checked: !$market }, ...markets.map(id => ({ id, label: id, checked: $market === id }))]}
    on:select={e => { $market = e.detail }}
  />
  <button class="btn" aria-pressed={paused} on:click={() => { paused = !paused }}>{paused ? 'Resume' : 'Pause'}</button>
</div>

{#if $simSkipped}
  <p class="note">{$simSkipped} {$simSkipped === 1 ? 'event was' : 'events were'} left out of the live feed in a burst. “Load older events” fetches what the engine has.</p>
{/if}

<div class="hold" aria-live="polite">
  {#if waiting}
    <button class="news" on:click={showWaiting} in:popIn out:popOut>
      <Icon name="arrow-up" size={13} />{waiting} new {waiting === 1 ? 'event' : 'events'}
    </button>
  {/if}
</div>

{#if rows.length === 0}
  {#if filtered}
    <Empty title="No event matches" icon="magnifying-glass">
      None of the {all.length} loaded is {[$type && `among the ${TYPES.find(t => t.id === $type)?.label.toLowerCase()}`, $market && `on ${$market}`, $q && `with “${$q}”`].filter(Boolean).join(', ')}.{more ? ' There may be some further back.' : ''}
      <svelte:fragment slot="actions">
        <button class="btn" on:click={clear}>Clear the filters</button>
        {#if more}<button class="btn" aria-busy={loading} on:click={loadOlder}>Load older events</button>{/if}
      </svelte:fragment>
    </Empty>
  {:else}
    <Empty title="Nothing has happened yet" icon="scroll">Orders, fills, rejections, faults and what you do on this page are listed here as they happen.</Empty>
  {/if}
{:else}
  <!-- svelte-ignore a11y-no-static-element-interactions -->
  <div class="log" role="table" aria-label="Sim events" on:pointerenter={e => { pointing = e.pointerType === 'mouse' }} on:pointerleave={() => { pointing = false }}>
    <div class="head" role="row">
      <span role="columnheader">Sim time</span><span role="columnheader">Kind</span><span role="columnheader">Market</span><span role="columnheader">What happened</span>
    </div>
    {#each rows as e (e.seq)}
      {@const kind = eventKind(e)}
      <div class="ev" role="row">
        <span class="t" role="cell" title="{fmtLogTs(e.ts)}, event {e.seq}">{fmtAt(e.at)}</span>
        <span class="k {kind.tone}" role="cell">{kind.word}</span>
        <span class="m" role="cell">{eventMarket(e) ?? ''}</span>
        <span class="w" role="cell">{eventText(e)}</span>
      </div>
    {/each}
  </div>
{/if}

<div class="foot">
  <p>
    {#if rows.length}<span class="number">{rows.length}</span> of <span class="number">{total}</span> {filtered ? 'matching ' : ''}{total === 1 ? 'event' : 'events'} loaded, newest first.{/if}
    {held && rows.length ? (paused ? ' Paused: new events wait.' : ' New events wait while you read.') : ''}
  </p>
  <div class="more">
    {#if total > rows.length}<button class="btn" on:click={() => { limit += PAGE }}>Show {Math.min(PAGE, total - rows.length)} more</button>{/if}
    {#if more && rows.length}<button class="btn" aria-busy={loading} on:click={loadOlder}>Load older events</button>{/if}
  </div>
</div>
{#if error}<p class="failed" role="alert">Could not load older events: {error}</p>{/if}
{#if $simInfo}
  <p class="about">{$simInfo.source}{$simInfo.seed !== null ? ` · seed ${$simInfo.seed}` : ''} · one tick every {$simInfo.tick} s{$mock ? ' · fixture data, answered in this page' : ''}</p>
{/if}

<style>
  .note { display: flex; gap: 8px; margin-bottom: 12px; font-size: 13px; color: var(--muted); }
  /* Takes no room, so the log does not move when the button comes or goes. */
  .hold { position: sticky; top: calc(var(--sticky-top, 0px) + 12px); z-index: 5; height: 0; display: flex; justify-content: center; }
  .news {
    display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 14px; white-space: nowrap;
    border-radius: 999px; background: var(--accent); color: var(--accent-ink); font-size: 12.5px; font-weight: 600;
    box-shadow: var(--shadow-pop);
  }

  .log { border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }
  .head, .ev { display: grid; grid-template-columns: 96px 104px 152px minmax(0, 1fr); gap: 0 16px; align-items: baseline; }
  .head {
    padding: 8px 0; border-bottom: 1px solid var(--border);
    font-family: var(--font-data); font-size: 10px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted-2);
  }
  .head span:first-child, .t { text-align: right; }
  /* A row off screen is not laid out or painted, so thousands of them scroll as few do. */
  .ev { padding: 5px 0; border-bottom: 1px solid var(--border-soft); font-size: 12.5px; content-visibility: auto; contain-intrinsic-size: auto 30px; }
  .ev:last-child { border-bottom: 0; }
  .ev:hover { background: var(--surface-2); }
  .t { font-family: var(--font-data); font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; }
  .k { font-size: 12px; color: var(--muted); }
  .k.good { color: var(--green-text); }
  .k.info { color: var(--accent-text); }
  .k.warn { color: var(--yellow-text); }
  .k.bad { color: var(--red-text); }
  .m { font-family: var(--font-data); font-size: 12px; color: var(--text-soft); overflow-wrap: anywhere; }
  .w { font-family: var(--font-data); font-size: 12px; color: var(--text); overflow-wrap: anywhere; }

  .foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px 24px; margin-top: 14px; }
  .foot p { font-size: 12.5px; color: var(--muted-2); }
  .about { margin-top: 16px; font-family: var(--font-data); font-size: 12px; color: var(--muted-2); overflow-wrap: anywhere; }
  .more { display: flex; flex-wrap: wrap; gap: 8px; }
  .failed { margin-top: 8px; font-size: 12.5px; color: var(--red-text); overflow-wrap: anywhere; }
  @media (max-width: 768px) {
    /* The search on a line of its own, the filters and Pause under it. */
    .toolbar :global(.search) { flex-basis: 100%; }
    .news { height: 40px; }
    .head { display: none; }
    .ev { grid-template-columns: auto minmax(0, 1fr) auto; gap: 4px 10px; padding: 8px 0; contain-intrinsic-size: auto 56px; }
    .k { order: 1; }
    .m { order: 2; }
    .t { order: 3; }
    .w { order: 4; grid-column: 1 / -1; }
  }
</style>
