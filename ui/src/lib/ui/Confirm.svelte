<!-- A confirm for a write with more to it than its button says: the title names the action and its object, the slot
     lists what will happen, and the button that goes ahead is a verb. Focus starts on Cancel when going ahead stops
     or deletes something, on the verb otherwise. A failure shows inside and the dialog stays open. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import Dialog from './Dialog.svelte'

  /** The action and its object: "Stop quote/btc"; the `title` slot may set the same words with a name's parts apart */
  export let title: string
  /** The button that goes ahead: "Stop" */
  export let verb: string
  /** The button that backs out */
  export let keep = 'Cancel'
  /** Going ahead stops or destroys something: focus starts on the way out */
  export let danger = false
  /** The action is running: the verb button shows it and nothing can be clicked twice */
  export let busy = false
  /** What went wrong, when it did */
  export let error = ''
  /** There is nothing to go ahead with yet (a plan still asked for, or blocked) */
  export let off = false

  const dispatch = createEventDispatcher<{ confirm: void, cancel: void }>()
</script>

<Dialog {title} width={520} closable={!busy} on:close={() => dispatch('cancel')}>
  <svelte:fragment slot="title"><slot name="title">{title}</slot></svelte:fragment>
  <slot />
  {#if error}<p class="failed" role="alert">{error}</p>{/if}
  <svelte:fragment slot="footer">
    <button type="button" class="btn" data-autofocus={danger ? '' : undefined} disabled={busy} on:click={() => dispatch('cancel')}>{keep}</button>
    <button type="button" class="btn wire" data-autofocus={danger ? undefined : ''} aria-busy={busy} disabled={off} on:click={() => dispatch('confirm')}>{verb}</button>
  </svelte:fragment>
</Dialog>

<style>
  .failed { margin-top: 12px; color: var(--red-text); font-size: 12.5px; line-height: 1.4; overflow-wrap: anywhere; }
</style>
