<!-- What a task runs with: each param by its key, with its value as the engine stores it. What runs at its process's
     default is grey. Edit opens the form (the stack's, when a stack declares the task). -->
<script lang="ts">
  import { editHref } from '$lib/taskActions'
  import type { Process, Task } from '$lib/types'
  import KeyValues from '$lib/ui/KeyValues.svelte'
  import { paramRows } from './task'

  export let task: Task
  export let proc: Process | null
  /** The stack that declares the task; null for none */
  export let stack: string | null = null

  $: rows = paramRows(task, proc)
</script>

<div class="acts"><a class="btn" href={editHref(task.key, stack)}>{stack ? 'Edit in its stack' : 'Edit'}</a></div>

{#if rows.length === 0}
  <p class="none">No params.</p>
{:else}
  <KeyValues>
    {#each rows as r (r.key)}
      <div><dt>{r.key}</dt><dd class:dflt={r.isDefault} title={r.isDefault ? 'The default' : undefined}>{r.text}</dd></div>
    {/each}
  </KeyValues>
{/if}

<style>
  .acts { display: flex; justify-content: flex-end; margin-bottom: 12px; }
  .none { padding: 14px 8px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border-soft); font-size: 13px; color: var(--muted); }
</style>
