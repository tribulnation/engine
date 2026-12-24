<!-- A sheet from the bottom edge of a phone: a grab handle, then the slot. Esc and a tap on the scrim close it; focus
     stays inside and returns to what opened it. Mount it while it is open. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import { lockScroll, trapFocus } from './focus'
  import { fadeIn, fadeOut, riseIn, riseOut } from './motion'

  /** What the sheet holds, for screen readers: "More pages" */
  export let label: string

  const dispatch = createEventDispatcher<{ close: void }>()
</script>

<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions a11y-no-noninteractive-element-interactions -->
<div class="scrim" use:lockScroll on:click|self={() => dispatch('close')} in:fadeIn|global out:fadeOut|global>
  <div
    class="sheet" role="dialog" aria-modal="true" aria-label={label} tabindex="-1"
    use:trapFocus on:keydown={e => { if (e.key === 'Escape') { e.stopPropagation(); dispatch('close') } }}
    in:riseIn|global out:riseOut|global
  >
    <div class="grab" aria-hidden="true"></div>
    <slot />
  </div>
</div>

<style>
  .scrim { position: fixed; inset: 0; z-index: var(--z-scrim); background: var(--backdrop); display: flex; align-items: flex-end; }
  .sheet {
    width: 100%; max-height: 80dvh; overflow-y: auto; outline: 0;
    background: var(--surface); border-top: 1px solid var(--border-2); border-radius: 18px 18px 0 0;
    padding: 8px 8px calc(16px + env(safe-area-inset-bottom)); box-shadow: 0 -8px 32px var(--shadow-color);
  }
  .grab { width: 40px; height: 4px; border-radius: 2px; background: var(--border-2); margin: 4px auto 8px; }
</style>
