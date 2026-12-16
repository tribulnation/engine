<!--
  Picks the variant of a tagged union (a maker's `process`, say): a segmented control, one
  segment per variant, named in plain words (`displayName`: "dYdX market maker"), its id and
  the model's description on hover; at phone width more than two go one under the other. With `none`, a first segment
  stands for no object at all. Fires `change` with the tag value (null for none).
-->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import type { FormUnion } from '$lib/types'
  import { displayName, stacksNarrow } from '$lib/utils'

  export let union: FormUnion
  /** The tag value picked; anything else picks none */
  export let value: unknown = undefined
  /** Labels the group, e.g. `process` */
  export let label: string = union.tag
  /** Offer a "None" segment */
  export let none = false
  export let invalid = false

  const dispatch = createEventDispatcher<{ change: string | null }>()

  $: names = union.variants.map(v => displayName(v.value))
</script>

<div class="vp seg" class:stack={stacksNarrow(names)} class:invalid role="radiogroup" aria-label={label}>
  {#if none}
    <button type="button" class="vp-seg seg-opt" class:on={value == null} role="radio" aria-checked={value == null} on:click={() => dispatch('change', null)}>None</button>
  {/if}
  {#each union.variants as v, i (v.value)}
    <button
      type="button"
      class="vp-seg seg-opt"
      class:on={value === v.value}
      role="radio"
      aria-checked={value === v.value}
      data-value={v.value}
      title={[v.value, v.description].filter(Boolean).join('\n')}
      on:click={() => value !== v.value && dispatch('change', v.value)}
    >{names[i]}</button>
  {/each}
</div>

