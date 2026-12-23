<!-- A stack's tasks, the ones that are not as declared first: each with its mark, and one line when it is off. A row
     opens the task, where its actions are. -->
<script lang="ts">
  import { shortReason, taskMark, tries } from '$lib/derive'
  import { failingKeys, now, procs, statusOf } from '$lib/live'
  import { stopWord } from '$lib/pages/tasks/list'
  import { taskHref } from '$lib/routes'
  import { driftLine } from '$lib/stacks'
  import type { TaskRow } from '$lib/stacks'
  import type { StackState, Task } from '$lib/types'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import RelTime from '$lib/ui/RelTime.svelte'

  export let s: StackState
  export let rows: TaskRow[]
  /** Every task the dashboard knows, by key */
  export let known: Map<string, Task>

  /** Not as declared first, each part in the declared order. */
  $: off = (r: TaskRow) => r.drift.length > 0 || $failingKeys.has(r.key)
  $: sorted = [...rows.filter(r => off(r)), ...rows.filter(r => !off(r))]
  $: cut = (key: string) => key.indexOf('/') + 1
</script>

{#if rows.length === 0}
  <p class="none">It declares no task.</p>
{:else}
  <List label="Tasks of {s.spec.name}" solo>
    {#each sorted as r (r.key)}
      {@const t = known.get(r.key)}
      {@const kinds = r.drift.map(d => d.kind)}
      <li>
        <a class="row" class:off={!t || t.status === 'stopped'} href={taskHref(r.key)}>
          {#if t}<Mark {...taskMark(t, $procs.get(t.process), $now)} />{:else}<Mark kind="stop" label="not running" />{/if}
          <span class="name"><span class="p">{r.key.slice(0, cut(r.key))}</span>{r.key.slice(cut(r.key))}</span>
          {#if t?.status === 'error'}
            <span class="when"><RelTime at={t.stopped_at} /></span>
            <span class="why bad">{shortReason(t.error) || 'failed'}</span>
          {:else if t && $failingKeys.has(t.key)}
            <span class="when warn">{tries(t, $procs.get(t.process))}</span>
            {#if t.error}<span class="why warn">{shortReason(t.error)}</span>{/if}
          {:else if t?.status === 'stopped'}
            <span class="when">{stopWord($statusOf(t).word)} <RelTime at={t.stopped_at} /></span>
          {:else if !t && r.drift.length}
            <!-- A task the lists no longer hold: the engine's own word on what is off. -->
            <span class="why {kinds.includes('failed') ? 'bad' : 'warn'}">{shortReason(driftLine(r.drift[0]))}</span>
          {:else if !t}
            <span class="when">not running</span>
          {:else if kinds.includes('params')}
            <span class="when warn">runs with other params</span>
          {:else if kinds.includes('running')}
            <span class="when warn">runs while the stack is paused</span>
          {:else if r.declared === null}
            <span class="when warn">not declared</span>
          {/if}
        </a>
      </li>
    {/each}
  </List>
{/if}

<style>
  .none { padding: 14px 8px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border-soft); font-size: 13px; color: var(--muted); }
</style>
