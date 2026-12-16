<!--
  One of a few choices, as a segmented control: an enum param's values, each in plain words
  (`optionLabel`), the raw value on hover. With `none`, a first segment stands for no value.
  The value picked is told by its text, so `"1"` picks the option 1. At phone width more than
  two long ones go one under the other. Fires `change` with the option picked (null for none).
-->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import { optionLabel, stacksNarrow } from '$lib/utils'

  export let options: unknown[]
  /** The value picked; one that is no option picks none */
  export let value: unknown = undefined
  export let id: string | undefined = undefined
  /** Names the group for a screen reader */
  export let label: string
  /** Offer a "None" segment */
  export let none = false
  export let invalid = false

  const dispatch = createEventDispatcher<{ change: unknown }>()

  $: picked = value == null ? null : String(value)
  $: labels = options.map(optionLabel)
</script>

<div class="seg" class:stack={stacksNarrow(labels)} class:invalid {id} role="radiogroup" aria-label={label}>
  {#if none}
    <button type="button" class="seg-opt" class:on={value == null || value === ''} role="radio" aria-checked={value == null || value === ''} on:click={() => dispatch('change', null)}>None</button>
  {/if}
  {#each options as opt, i (opt)}
    <button
      type="button"
      class="seg-opt"
      class:on={picked === String(opt)}
      role="radio"
      aria-checked={picked === String(opt)}
      title={String(opt)}
      on:click={() => picked !== String(opt) && dispatch('change', opt)}
    >{labels[i]}</button>
  {/each}
</div>
