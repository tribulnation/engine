<!-- Set a simulated asset's price outright, or how much it moves by itself. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import * as api from '$lib/api'
  import { dec, patchSim } from '$lib/sim'
  import type { AssetData } from '$lib/sim'
  import Dialog from '$lib/ui/Dialog.svelte'
  import { reveal } from './reveal'

  /** The asset, as it is now: its price walks while the dialog is open */
  export let asset: AssetData
  /** Its price as the page shows it */
  export let price: string

  const dispatch = createEventDispatcher<{ close: void, done: void }>()

  let mid = ''
  let volatility = dec(asset.volatility)
  let busy = false
  let error = ''

  $: newMid = mid.trim()
  $: newVolatility = volatility.trim() !== dec(asset.volatility) ? volatility.trim() : ''
  $: changed = !!(newMid || newVolatility)

  const positive = (x: string) => Number.isFinite(Number(x)) && Number(x) > 0

  async function set() {
    if (!changed || busy) return
    error = newMid && !positive(newMid) ? `The price must be a number above 0, like ${price.replace(/,/g, '')}.`
      : newVolatility && !(Number(newVolatility) >= 0) ? 'The volatility must be a number, 0 or more.' : ''
    if (error) return
    busy = true
    try {
      // One after the other: each answers with the whole asset.
      let got: AssetData | null = null
      if (newVolatility) got = await api.setVolatility(asset.id, newVolatility)
      if (newMid) got = await api.setMid(asset.id, newMid)
      const next = got
      if (next) patchSim(s => ({ ...s, assets: s.assets.map(a => a.id === next.id ? next : a) }))
      dispatch('done')
    } catch (e) {
      error = api.describeError(e)
    } finally {
      busy = false
    }
  }
</script>

<Dialog title="{asset.id} price and volatility" icon="sliders-horizontal" width={420} closable={!busy} on:close={() => dispatch('close')}>
  <form id="asset-form" on:submit|preventDefault={set}>
    <label class="fg">
      <span class="fl">Price <span class="fl-hint">jumps there at once; now {price}</span></span>
      <input class="fi mono" inputmode="decimal" autocomplete="off" placeholder={price.replace(/,/g, '')} bind:value={mid} />
    </label>
    <label class="fg">
      <span class="fl">Volatility <span class="fl-hint">how far the price walks: its relative standard deviation per √second</span></span>
      <input class="fi mono" inputmode="decimal" autocomplete="off" bind:value={volatility} />
    </label>
    {#if error}<p class="failed" role="alert" use:reveal>{error}</p>{/if}
  </form>
  <svelte:fragment slot="footer">
    <button type="button" class="btn" disabled={busy} on:click={() => dispatch('close')}>Cancel</button>
    <button class="btn primary" form="asset-form" disabled={!changed} aria-busy={busy}>Set</button>
  </svelte:fragment>
</Dialog>

<style>
  .fg { display: block; }
  .failed { padding: 8px 10px; border-radius: var(--radius); background: var(--red-soft); color: var(--red-text); font-size: 12.5px; overflow-wrap: anywhere; }
</style>
