<!-- Nothing to show, said by its cause: first use ("No stacks yet" and how to make one), a filter that matches nothing
     (and a way to clear it), or all done. Never a blank table. -->
<script lang="ts">
  import Icon from './Icon.svelte'
  import type { IconName } from './icons'

  export let title: string
  export let icon: IconName = 'check-circle'
  /** `good` for "all done", `quiet` for "nothing here" */
  export let tone: 'good' | 'quiet' = 'quiet'
</script>

<div class="none {tone}">
  <span class="glyph"><Icon name={icon} size={18} /></span>
  <div class="words">
    <p class="title">{title}</p>
    {#if $$slots.default}<p class="text"><slot /></p>{/if}
  </div>
  {#if $$slots.actions}<div class="acts"><slot name="actions" /></div>{/if}
</div>

<style>
  .none {
    display: flex; align-items: center; gap: 12px; flex-wrap: wrap; padding: 18px 0;
    border-top: 1px solid var(--border); border-bottom: 1px solid var(--border);
  }
  .glyph { width: 32px; height: 32px; flex: none; display: inline-flex; align-items: center; justify-content: center; border-radius: var(--radius); background: var(--surface-2); color: var(--muted-2); }
  .good .glyph { background: var(--green-soft); color: var(--green-text); }
  .words { flex: 1 1 240px; min-width: 0; }
  .title { font-size: 13.5px; font-weight: 600; }
  .text { font-size: 13px; color: var(--muted); margin-top: 1px; }
  .acts { display: flex; flex-wrap: wrap; gap: 8px; }
</style>
