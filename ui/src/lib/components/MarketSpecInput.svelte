<!--
  Input for a `MarketSpec` param: the market picker plus an editable multiplier, labelled (asset units
  per unit of the market's quantity). Picking a market from the catalogue fills in its
  multiplier; a typed market keeps the current one. A blank multiplier is left out, so it
  defaults to 1. Fires `change` with `{market, multiplier?}`, or `''` when both are blank.
  The `before` and `after` slots add inputs to the row, as in `MarketPicker`.
-->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import MarketPicker from './MarketPicker.svelte'
  import { formatMarketSpec, parseMarketSpec } from '$lib/markets'
  import type { MarketEntry, MarketSpecValue } from '$lib/markets'

  /** A `MarketSpec` object, a plain market ID, or empty */
  export let value: unknown = ''
  export let id: string | undefined = undefined
  /** E.g. the param's default spec */
  export let placeholder: unknown = undefined
  export let invalid = false

  const dispatch = createEventDispatcher<{ change: MarketSpecValue | '' }>()

  $: spec = parseMarketSpec(value)
  $: shown = parseMarketSpec(placeholder)

  function emit(market: string, multiplier: string) {
    const next = formatMarketSpec(market, multiplier)
    value = next
    dispatch('change', next)
  }

  // Handlers read `value` rather than `spec`: a pick fires `change` then `pick` in one go,
  // before reactive statements catch up.
  function onMarket(market: string) {
    emit(market, parseMarketSpec(value).multiplier)
  }

  function onMultiplier(multiplier: string) {
    emit(parseMarketSpec(value).market, multiplier)
  }

  function onPick(entry: MarketEntry) {
    emit(parseMarketSpec(value).market, entry.multiplier)
  }
</script>

<MarketPicker
  {id}
  {invalid}
  stop="market"
  placeholder={shown.market || undefined}
  value={spec.market}
  on:change={e => onMarket(e.detail)}
  on:pick={e => onPick(e.detail)}
  on:keydown
>
  <slot name="before" slot="before" />
  <svelte:fragment slot="after">
    <label class="ms-mult" title="Asset units per unit of the market's quantity">
      <span class="ms-lbl">Multiplier</span>
      <input
        class="fi mono"
        class:invalid
        type="text"
        inputmode="decimal"
        spellcheck="false"
        autocomplete="off"
        aria-label="Multiplier"
        placeholder={shown.multiplier || '1'}
        value={spec.multiplier}
        on:input={e => onMultiplier(e.currentTarget.value)}
        on:keydown
      />
    </label>
    <slot name="after" />
  </svelte:fragment>
</MarketPicker>

<style>
  .ms-mult { display: flex; align-items: center; gap: 6px; flex: 0 0 auto; }
  .ms-mult > .fi { width: 72px; }
  .ms-lbl { color: var(--text-3); font-size: var(--fs-sm); }
</style>
