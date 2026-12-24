<!-- Before a task is started: which process. The page is the list of their names (ProcessList), each a link to its
     form, and the filter has the focus, so a name can be typed at once. -->
<script lang="ts">
  import { newTaskHref } from '$lib/routes'
  import { loaded, processes } from '$lib/stores'
  import ProcessList from './ProcessList.svelte'
</script>

<h1><span class="verb">start</span> a task</h1>
{#if $loaded && $processes.length === 0}
  <p class="none">The engine has no process registered. They are declared in its config.</p>
{:else}
  <ProcessList processes={$processes} href={newTaskHref} focus main />
{/if}

<style>
  h1 { font: 600 20px/32px var(--font-data); letter-spacing: -0.01em; margin-bottom: 12px; }
  h1::before { content: '›\00a0'; color: var(--accent-text); }
  .verb { color: var(--muted); font-weight: 400; }
  .none { padding-top: 12px; font-size: 13px; color: var(--muted); }
  @media (max-width: 768px) {
    h1 { font-size: 18px; }
  }
</style>
