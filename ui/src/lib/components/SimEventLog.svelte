<!-- The sim event log, newest first: orders, fills, faults, the operator's controls and kills, with filters. -->
<script lang="ts">
  import { afterUpdate, beforeUpdate } from 'svelte'
  import * as api from '$lib/api'
  import { eventColor, eventMarket, fmtAt, fmtEvent, simEvents, simSkipped, simState } from '$lib/sim'
  import type { EventData, EventType } from '$lib/sim'
  import { fmtLogTs } from '$lib/utils'

  const GROUPS: { id: string, label: string, types: EventType[] }[] = [
    { id: 'fills', label: 'fills', types: ['fill'] },
    { id: 'orders', label: 'orders', types: ['placed', 'cancelled'] },
    { id: 'rejects', label: 'rejects', types: ['rejected'] },
    { id: 'faults', label: 'faults', types: ['fault'] },
    { id: 'controls', label: 'controls and kills', types: ['control', 'kill'] },
    { id: 'violations', label: 'violations', types: ['self_trade', 'rule_violation'] },
  ]

  /** Groups shown; all of them at first. */
  let shown = new Set(GROUPS.map(g => g.id))
  let market = ''
  let text = ''
  /** Events fetched with "Load older", beyond what the feed keeps. */
  let older: EventData[] = []
  let loading = false
  let error = ''
  let exhausted = false

  let box: HTMLDivElement
  let prev = { top: 0, height: 0 }

  $: types = new Set(GROUPS.filter(g => shown.has(g.id)).flatMap(g => g.types))
  $: all = merge(older, $simEvents)
  $: needle = text.trim().toLowerCase()
  $: rows = all
    .filter(e => types.has(e.type) && (!market || eventMarket(e) === market) && (!needle || fmtEvent(e).toLowerCase().includes(needle)))
    .reverse()
  $: markets = $simState?.markets.map(m => m.id) ?? []

  function merge(a: EventData[], b: EventData[]): EventData[] {
    if (!a.length) return b
    const first = b[0]?.seq ?? Infinity
    return [...a.filter(e => e.seq < first), ...b]
  }

  function toggle(id: string) {
    const next = new Set(shown)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    shown = next
  }

  async function loadOlder() {
    const oldest = all[0]?.seq
    if (oldest === undefined) return
    loading = true
    error = ''
    try {
      const got = await api.fetchSimEvents({ before: oldest, limit: 500 })
      exhausted = got.length < 500
      older = [...got, ...older]
    } catch (e) {
      error = api.describeError(e)
    } finally {
      loading = false
    }
  }

  // Newest first: at the top the log follows new events; scrolled down, it keeps its place.
  beforeUpdate(() => {
    if (box) prev = { top: box.scrollTop, height: box.scrollHeight }
  })
  afterUpdate(() => {
    if (box && prev.top > 4) box.scrollTop = prev.top + box.scrollHeight - prev.height
  })
</script>

<div class="filters">
  <div class="chips">
    {#each GROUPS as g (g.id)}
      <button class="chip" class:c-blue={shown.has(g.id)} aria-pressed={shown.has(g.id)} on:click={() => toggle(g.id)}>{g.label}</button>
    {/each}
  </div>
  <select class="fs small" bind:value={market} aria-label="Market">
    <option value="">all markets</option>
    {#each markets as m (m)}<option value={m}>{m}</option>{/each}
  </select>
  <input class="fi small" placeholder="Filter text" bind:value={text} aria-label="Filter text" />
</div>

{#if $simSkipped}
  <div class="hint">{$simSkipped} events came too fast for the feed and are not listed; the checks still count them.</div>
{/if}

<div class="log mono" bind:this={box}>
  {#each rows as e (e.seq)}
    <div class="row">
      <span class="ts" title="seq {e.seq}">{fmtLogTs(e.ts)}</span>
      <span class="at">{fmtAt(e.at)}</span>
      <span class="chip ty {eventColor(e)}">{e.type}</span>
      <span class="msg">{fmtEvent(e)}</span>
    </div>
  {:else}
    <div class="none">No events{all.length ? ' match the filters' : ' yet'}.</div>
  {/each}
  {#if all.length && !exhausted && all[0].seq > 0}
    <div class="more">
      <button class="btn small" disabled={loading} on:click={loadOlder}>{loading ? 'Loading…' : 'Load older'}</button>
      {#if error}<span class="ferr">{error}</span>{/if}
    </div>
  {/if}
</div>

<style>
  .filters { display: flex; flex-wrap: wrap; align-items: center; gap: var(--s2); margin-bottom: var(--s2); }
  .chips { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .fi.small, .fs.small { height: 26px; padding: 0 var(--s2); font-size: var(--fs-sm); width: auto; }
  .fi.small { min-width: 160px; flex: 1; max-width: 280px; }
  .hint, .none { font-size: var(--fs-sm); color: var(--text-3); }
  .none { padding: var(--s3); font-family: inherit; }

  .log {
    max-height: 60vh; overflow-y: auto;
    background: var(--bg); border: 1px solid var(--border); border-radius: var(--r);
    font-size: 11px; line-height: 1.6;
  }
  .row { display: flex; gap: var(--s2); align-items: baseline; padding: 1px var(--s3); border-bottom: 1px solid var(--border); }
  .row:last-child { border-bottom: none; }
  .ts { color: var(--text-3); flex-shrink: 0; }
  .at { color: var(--text-3); flex-shrink: 0; min-width: 64px; }
  .ty { flex-shrink: 0; min-width: 64px; justify-content: center; }
  .msg { color: var(--text); overflow-wrap: anywhere; }
  .more { display: flex; align-items: center; gap: var(--s2); padding: var(--s2) var(--s3); }

  @media (max-width: 720px) {
    .ts { display: none; }
    .row { flex-wrap: wrap; gap: 2px var(--s2); }
  }
</style>
