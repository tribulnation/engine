<!-- Attributed control actions (who started, stopped or restarted what), newest first. -->
<script lang="ts">
  import { selectStack, selectTask } from '$lib/stores'
  import { stackActor } from '$lib/stacks'
  import { ACTION_LABEL } from '$lib/status'
  import { fmtTime } from '$lib/utils'
  import type { ControlAction, ControlActionKind } from '$lib/types'

  export let actions: ControlAction[]
  export let empty = 'No control actions since the page opened.'

  const COLOR: Record<ControlActionKind, string> = {
    start: 'c-green',
    'auto-start': 'c-green',
    restart: 'c-blue',
    stop: 'c-orange',
    'auto-stop': 'c-orange',
  }

  /** Actors that are task keys (`process/id`) link to the task; `stack:<name> by <actor>` to the stack. */
  function isTaskKey(actor: string): boolean {
    return actor.includes('/')
  }
</script>

{#if actions.length === 0}
  <div class="empty">
    <div class="empty-title">No activity yet</div>
    <div class="empty-hint">{empty}</div>
  </div>
{:else}
  <ol class="feed">
    {#each actions as a, i (`${a.ts}-${a.key}-${a.action}-${i}`)}
      {@const stack = stackActor(a.actor)}
      <li class="item">
        <span class="ts mono">{fmtTime(a.ts)}</span>
        <span class="chip {COLOR[a.action]}">{ACTION_LABEL[a.action]}</span>
        <button class="link mono key" on:click={() => selectTask(a.key)}>{a.key}</button>
        <span class="by">
          by
          {#if stack}
            <button class="link mono" on:click={() => selectStack(stack.stack)}>stack {stack.stack}</button>
            {#if stack.by}
              <span>({stack.by})</span>
            {/if}
          {:else if isTaskKey(a.actor)}
            <button class="link mono" on:click={() => selectTask(a.actor)}>{a.actor}</button>
          {:else}
            <span class="chip">{a.actor}</span>
          {/if}
          {#if a.cause}
            (requires <button class="link mono" on:click={() => a.cause && selectTask(a.cause)}>{a.cause}</button>)
          {/if}
        </span>
      </li>
    {/each}
  </ol>
{/if}

<style>
  .feed { list-style: none; display: flex; flex-direction: column; }
  .item {
    display: flex; align-items: center; gap: var(--s2) var(--s3); flex-wrap: wrap;
    padding: var(--s2) 0; border-bottom: 1px solid var(--border);
    font-size: var(--fs-md);
  }
  .ts { color: var(--text-3); font-size: var(--fs-sm); min-width: 64px; }
  .key { font-size: var(--fs-sm); color: var(--text); }
  .by { display: inline-flex; align-items: center; gap: 6px; color: var(--text-3); font-size: var(--fs-sm); }
  .by .link { color: var(--text-2); }
</style>
