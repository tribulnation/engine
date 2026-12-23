<!-- A part of the page that could not load: what failed in plain words, the engine's own message, and a retry.
     Only this part degrades; it is never shown as "empty". -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import Icon from './Icon.svelte'

  /** What failed: "Could not load the stack's history" */
  export let title: string
  /** The engine's message, as it came */
  export let message = ''
  /** A retry is running */
  export let busy = false

  const dispatch = createEventDispatcher<{ retry: void }>()
</script>

<div class="err" role="alert">
  <span class="glyph"><Icon name="warning" size={18} /></span>
  <div class="words">
    <p class="title">{title}</p>
    {#if message}<p class="text mono">{message}</p>{/if}
    {#if $$slots.default}<p class="text"><slot /></p>{/if}
  </div>
  <button class="btn" aria-busy={busy} on:click={() => dispatch('retry')}><Icon name="arrow-clockwise" size={14} />Try again</button>
</div>

<style>
  .err {
    display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 14px 16px;
    border: 1px solid color-mix(in srgb, var(--red) 40%, transparent); background: color-mix(in srgb, var(--red) 6%, transparent);
    border-radius: var(--radius);
  }
  .glyph { color: var(--red-text); flex: none; }
  .words { flex: 1 1 240px; min-width: 0; }
  .title { font-size: 13.5px; font-weight: 600; }
  .text { font-size: 12.5px; color: var(--text-soft); margin-top: 2px; overflow-wrap: anywhere; }
</style>
