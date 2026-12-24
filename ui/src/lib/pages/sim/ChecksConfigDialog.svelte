<!-- The checks' config as the engine holds it, to edit: groups of markets that must net out, position limits, and how
     long things may take. Applying it starts the checks again from now. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import * as api from '$lib/api'
  import type { ChecksConfigData, ChecksConfigReq, ChecksData } from '$lib/sim'
  import Dialog from '$lib/ui/Dialog.svelte'
  import { reveal } from './reveal'

  export let config: ChecksConfigData
  /** Violations counted so far, which applying forgets */
  export let violations: number

  const dispatch = createEventDispatcher<{ close: void, applied: ChecksData }>()

  let text = JSON.stringify(config, null, 2)
  let busy = false
  let error = ''

  async function apply() {
    if (busy) return
    error = ''
    let next: ChecksConfigReq
    try {
      next = JSON.parse(text) as ChecksConfigReq
    } catch (e) {
      error = `This is not valid JSON: ${api.describeError(e)}`
      return
    }
    busy = true
    try {
      dispatch('applied', await api.resetChecks(next))
    } catch (e) {
      error = api.describeError(e)
    } finally {
      busy = false
    }
  }
</script>

<Dialog title="Edit the checks' config" icon="sliders-horizontal" width={640} closable={!busy} on:close={() => dispatch('close')}>
  <form id="checks-form" on:submit|preventDefault={apply}>
    <p class="how">
      <span class="mono">groups</span> are markets whose positions must net to a target, each with a multiplier;
      <span class="mono">limits</span> are the largest long and short per market, as <span class="mono">[long, short]</span>;
      <span class="mono">settle_within</span>, <span class="mono">track_within</span> and <span class="mono">interval</span> are seconds.
    </p>
    <textarea class="cfg" spellcheck="false" autocomplete="off" aria-label="The checks' config, as JSON" bind:value={text}></textarea>
    {#if violations}<p class="cost">Forgets the {violations} {violations === 1 ? 'violation' : 'violations'} counted so far.</p>{/if}
    {#if error}<p class="failed" role="alert" use:reveal>{error}</p>{/if}
  </form>
  <svelte:fragment slot="footer">
    <button type="button" class="btn" disabled={busy} on:click={() => dispatch('close')}>Cancel</button>
    <button class="btn primary" form="checks-form" aria-busy={busy}>Apply</button>
  </svelte:fragment>
</Dialog>

<style>
  .how, .cost { font-size: 12.5px; color: var(--muted); }
  .cfg {
    display: block; width: 100%; min-height: 280px; margin: 10px 0; padding: 10px 12px; resize: vertical; white-space: pre; overflow: auto;
    background: var(--surface-2); border: 1px solid var(--border); border-radius: var(--radius); outline: 0;
    font-family: var(--font-data); font-size: 12px; line-height: 1.55; color: var(--text); tab-size: 2;
  }
  .cfg:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
  .failed { margin-top: 10px; padding: 8px 10px; border-radius: var(--radius); background: var(--red-soft); color: var(--red-text); font-size: 12.5px; overflow-wrap: anywhere; }
  @media (max-width: 768px) {
    .cfg { font-size: 16px; min-height: 240px; }
  }
</style>
