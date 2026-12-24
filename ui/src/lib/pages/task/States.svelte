<!-- A running task's States, live: each name with its value as the engine holds it, and how old that value is. A
     value that changes after a quiet spell is highlighted once; one that ticks all the time (a price) just changes.
     A list or an object reads on one line; a click lays it out. -->
<script lang="ts">
  import { taskStates } from '$lib/stores'
  import type { StateValue } from '$lib/types'
  import KeyValues from '$lib/ui/KeyValues.svelte'
  import RelTime from '$lib/ui/RelTime.svelte'
  import { flash } from '$lib/ui/motion'
  import { fmtTime } from '$lib/utils'
  import { valueText } from './task'

  /** The task, `process/id` */
  export let key: string
  /** The States its process shows on the dashboard, in its order */
  export let names: string[]

  /** A value that changed less than this ago is ticking: its next change is no news */
  const QUIET = 10_000

  $: values = $taskStates[key]?.values ?? {}

  /** The nested values laid out, by name */
  let open: Record<string, boolean> = {}
  const nested = (v: unknown) => typeof v === 'object' && v !== null && Object.keys(v).length > 0

  /** Per State: what it last held, when that changed, and a count that goes up at each change worth a highlight. */
  let seen: Record<string, { text: string, at: number, news: number }> = {}
  let seenKey = ''
  $: news = mark(key, values)
  function mark(k: string, vals: Record<string, StateValue>): Record<string, number> {
    if (k !== seenKey) {
      seenKey = k
      seen = {}
    }
    for (const [name, v] of Object.entries(vals)) {
      const text = JSON.stringify(v.value)
      const at = Date.parse(v.updated_at)
      const was = seen[name]
      if (!was) seen[name] = { text, at, news: 0 }
      else if (was.text !== text) seen[name] = { text, at, news: at - was.at > QUIET ? was.news + 1 : was.news }
    }
    return Object.fromEntries(Object.entries(seen).map(([name, s]) => [name, s.news]))
  }
</script>

<KeyValues>
  {#each names as name (name)}
    {@const v = values[name]}
    <div>
      <dt>{name}</dt>
      <dd class:dflt={!v || v.value === null} title={v ? `Set at ${fmtTime(v.updated_at)}` : undefined}>
        <span class="v">
          {#if v && nested(v.value)}
            <button type="button" class="tree" aria-expanded={!!open[name]} aria-label="{name}: {open[name] ? 'on one line' : 'lay it out'}" on:click={() => { open = { ...open, [name]: !open[name] } }}>
              <svg class="caret" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg><span use:flash={news[name]}>{open[name] ? JSON.stringify(v.value, null, 2) : valueText(v.value)}</span>
            </button>
          {:else}
            <span use:flash={news[name]}>{v ? valueText(v.value) : 'no value yet'}</span>
          {/if}
          {#if v?.truncated}<span class="cut">the engine sent only its start</span>{/if}
        </span>
        {#if v}<span class="age"><RelTime at={v.updated_at} /></span>{/if}
      </dd>
    </div>
  {/each}
</KeyValues>

<style>
  dd { display: flex; align-items: baseline; gap: 16px; }
  .v { flex: 1; min-width: 0; }
  .age { flex: none; font-size: 12px; color: var(--muted-2); white-space: nowrap; }
  .age :global(.number), .age :global(.number-unit) { color: inherit; font-size: inherit; }
  .tree { display: inline-flex; align-items: baseline; gap: 8px; max-width: 100%; text-align: left; font: inherit; color: inherit; white-space: pre-wrap; overflow-wrap: anywhere; cursor: pointer; }
  .tree > span { min-width: 0; }
  .caret { flex: none; fill: none; stroke: var(--muted-2); stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  .tree:hover .caret { stroke: var(--text); }
  .tree[aria-expanded='true'] .caret { transform: rotate(90deg); }
  .cut { display: block; font-family: var(--font-body); font-size: 12px; color: var(--muted-2); }
  @media (max-width: 768px) {
    .tree { min-height: 40px; margin: -10px 0; padding: 10px 0; }
  }
</style>
