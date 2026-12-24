<!-- A dialog: a titled panel over a scrim, a sheet from the bottom on a phone. Focus goes inside and stays there, Esc and
     a click on the scrim close it, and focus returns to what opened it. Mount it while it is open:
     `{#if open}<Dialog title="…" on:close={() => (open = false)}>…</Dialog>{/if}`. Put `data-autofocus` on the control
     that should have focus first. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import Icon from './Icon.svelte'
  import type { IconName } from './icons'
  import { lockScroll, trapFocus } from './focus'
  import { fadeIn, fadeOut, popIn, popOut } from './motion'

  export let title: string
  export let icon: IconName | null = null
  /** Colours the icon: `warn` for a step with a consequence */
  export let tone: 'accent' | 'warn' | 'bad' = 'accent'
  /** The panel's width on a desktop, in px */
  export let width = 560
  /** False while a write is running: Esc, the scrim and the close button do nothing */
  export let closable = true

  const dispatch = createEventDispatcher<{ close: void }>()
  const id = `dlg-${Math.random().toString(36).slice(2, 8)}`

  function close() {
    if (closable) dispatch('close')
  }
</script>

<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions a11y-no-noninteractive-element-interactions -->
<div class="scrim" use:lockScroll on:click|self={close} in:fadeIn|global out:fadeOut|global>
  <div
    class="dlg {tone}" role="dialog" aria-modal="true" aria-labelledby={id} tabindex="-1" style="--w: {width}px"
    use:trapFocus on:keydown={e => { if (e.key === 'Escape') { e.stopPropagation(); close() } }}
    in:popIn|global={{ y: 8, sheet: true }} out:popOut|global={{ y: 8, sheet: true }}
  >
    <header>
      {#if icon}<span class="d-icon"><Icon name={icon} size={18} /></span>{/if}
      <h2 {id}><slot name="title">{title}</slot></h2>
      <button type="button" class="iconbtn" aria-label="Close" disabled={!closable} on:click={close}><Icon name="x" size={16} /></button>
    </header>
    <div class="body"><slot /></div>
    {#if $$slots.footer}<footer><slot name="footer" /></footer>{/if}
  </div>
</div>

<style>
  .scrim {
    position: fixed; inset: 0; z-index: var(--z-scrim); background: var(--backdrop);
    display: flex; justify-content: center; align-items: flex-start; padding: 14vh 16px 16px;
  }
  .dlg {
    width: min(var(--w), 100%); max-height: 76vh; display: flex; flex-direction: column; outline: 0;
    background: var(--surface); border: 1px solid var(--border-2); border-radius: var(--radius); box-shadow: var(--shadow-pop);
  }
  header { display: flex; align-items: center; gap: 10px; padding: 12px 10px 0 20px; }
  .d-icon { color: var(--accent-text); flex: none; }
  .warn .d-icon { color: var(--yellow-text); }
  .bad .d-icon { color: var(--red-text); }
  h2 { flex: 1; min-width: 0; font-family: var(--font-data); font-size: 15px; font-weight: 600; letter-spacing: -0.01em; overflow-wrap: anywhere; }
  .body { padding: 12px 20px 4px; overflow-y: auto; font-size: 13.5px; line-height: 1.5; color: var(--text-soft); }
  footer { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 8px; padding: 16px 20px 20px; }
  @media (max-width: 768px) {
    .scrim { align-items: flex-end; padding: 0; }
    .dlg { width: 100%; max-height: 86dvh; border-radius: 14px 14px 0 0; border-width: 1px 0 0; padding-bottom: env(safe-area-inset-bottom); }
    footer :global(.btn) { flex: 1; }
  }
</style>
