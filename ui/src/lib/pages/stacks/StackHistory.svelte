<!-- A stack's stored history, newest first: every apply, pause, resume, takeover and removal, with who did it and
     what came of it. An entry that ran a plan opens to show each step and how it went. It loads again by itself
     when the stack changes. -->
<script lang="ts">
  import { activityRows, stackHistory } from '$lib/activity'
  import type { ActivityRow } from '$lib/activity'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import KeyValues from '$lib/ui/KeyValues.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { fmtTime } from '$lib/utils'

  export let name: string

  const VERB = { create: 'start', restart: 'restart', stop: 'stop', unchanged: 'keep' } as const

  $: history = stackHistory(name)
  $: past = activityRows($history.entries ?? [])
  let retrying = false

  async function retry() {
    retrying = true
    await history.reload()
    retrying = false
  }

  /** What an entry's plan did, step by step; what it left alone is not listed. */
  function steps(row: ActivityRow): { key: string, verb: string, came: string }[] {
    const e = row.entry
    if (!e || !('stack' in e)) return []
    const done = e.result?.steps ?? e.plan?.steps.map(s => ({ key: s.key, action: s.action, outcome: 'done' as const, error: null })) ?? []
    return done.filter(s => s.action !== 'unchanged').map(s => ({
      key: s.key, verb: VERB[s.action], came: s.outcome === 'failed' ? `failed: ${s.error ?? 'no reason given'}` : s.outcome === 'skipped' ? 'skipped' : '',
    }))
  }
</script>

{#if $history.error}
  <div class="failed"><ErrorState title="Could not load the stack's history" message={$history.error} busy={retrying} on:retry={retry} /></div>
{/if}
{#if !$history.entries}
  {#if !$history.error}<Skeleton rows={3} label="Loading the stack's history" />{/if}
{:else if past.length === 0}
  <p class="none">Nothing has been done to it yet.</p>
{:else}
  <KeyValues>
    {#each past as row (row.id)}
      {@const did = steps(row)}
      <div>
        <dt><time datetime={row.ts}>{fmtTime(row.ts)}</time></dt>
        <dd class:bad={row.tone === 'bad'}>
          {#if did.length}
            <details>
              <summary>{row.verb} by {row.actor}{row.note ? `, ${row.note}` : ''}<svg class="caret" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg></summary>
              <ul>{#each did as d (d.verb + d.key)}<li><span class="verb">{d.verb}</span> {d.key}{d.came ? ` · ${d.came}` : ''}</li>{/each}</ul>
            </details>
          {:else}
            {row.verb} by {row.actor}{row.note ? `, ${row.note}` : ''}
          {/if}
        </dd>
      </div>
    {/each}
  </KeyValues>
{/if}

<style>
  .failed { margin-bottom: 14px; }
  .none { padding: 14px 8px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border-soft); font-size: 13px; color: var(--muted); }
  .bad { color: var(--red-text); }
  summary { cursor: pointer; list-style: none; }
  summary::-webkit-details-marker { display: none; }
  .caret { margin-left: 10px; fill: none; stroke: var(--muted); stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  summary:hover .caret { stroke: var(--text); }
  details[open] .caret { transform: rotate(90deg); }
  ul { list-style: none; margin-top: 6px; color: var(--muted); }
  .verb { color: var(--muted-2); }
  @media (max-width: 768px) {
    summary { min-height: 40px; margin: -10px 0; padding: 10px 0; }
    details[open] summary { margin-bottom: 0; padding-bottom: 0; min-height: 30px; }
  }
</style>
