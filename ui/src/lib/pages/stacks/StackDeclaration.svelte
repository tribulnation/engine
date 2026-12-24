<!-- What a stack declares, as the engine stores it. Edit opens its form. -->
<script lang="ts">
  import { editStackHref } from '$lib/routes'
  import type { StackState } from '$lib/types'

  export let s: StackState

  $: busy = s.status === 'applying' || s.status === 'deleting'
</script>

<div class="acts">
  {#if busy}<span class="btn" aria-disabled="true">Edit</span>{:else}<a class="btn" href={editStackHref(s.spec.name)}>Edit</a>{/if}
</div>
<pre>{JSON.stringify(s.spec, null, 2)}</pre>

<style>
  .acts { display: flex; justify-content: flex-end; margin-bottom: 12px; }
  .acts [aria-disabled] { opacity: 0.4; cursor: not-allowed; }
  pre {
    padding: 12px 14px; background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius);
    font-family: var(--font-data); font-size: 12.5px; line-height: 1.55; color: var(--text-soft); white-space: pre-wrap; overflow-wrap: anywhere;
  }
</style>
