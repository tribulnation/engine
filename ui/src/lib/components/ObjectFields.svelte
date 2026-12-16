<!--
  Input for a nested object (a model inside the params): an input per field (`FieldGrid`,
  by the same rules as top-level params), under its heading with no box of its own; with
  `fold`, only what is set shows, the rest behind one expander. Clearing a field leaves it out, so it
  takes its default, and an object left empty is sent as nothing; keys the fields don't
  cover are kept as they are and listed under it. With `issues`, each input shows its own.
  For a tagged union (`union`), a variant picker heads it and the fields are the picked
  variant's; switching keeps the fields the variants share, and the tag is sent.
-->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import type { FormField, FormUnion } from '$lib/types'
  import { fmtValue, isRecord, switchVariant, variantOf, variantPath, withField } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import FieldGrid from './FieldGrid.svelte'
  import VariantPicker from './VariantPicker.svelte'

  /** An object; anything else is empty */
  export let value: unknown = undefined
  /** The object's fields; for a tagged union, unused */
  export let fields: FormField[] = []
  /** A tagged union's variants */
  export let union: FormUnion | null = null
  /** Show only the fields that are set, the rest behind an expander (`FieldGrid`) */
  export let fold = false
  /** For a tagged union, offer no object at all */
  export let nullable = false
  export let id: string
  export let invalid = false
  /** Validation issues by `loc` path */
  export let issues: Issues = {}
  /** This object's `loc` path: empty for the root; null for none (in an empty row), so no issues */
  export let path: string | null = ''
  /** Out: a number or JSON input further down holds unfinished text */
  export let incomplete = false

  const dispatch = createEventDispatcher<{ change: Record<string, unknown> | null }>()

  $: item = isRecord(value) ? value : {}
  $: variant = union ? variantOf(union, item) : undefined
  $: shown = union ? variant?.fields ?? [] : fields
  $: at = variantPath(union, path, item)
  $: known = new Set([...shown.map(f => f.key), ...(union ? [union.tag] : [])])
  $: extra = Object.keys(item).filter(k => !known.has(k))

  function send(next: Record<string, unknown> | null) {
    value = next && Object.keys(next).length ? next : null
    dispatch('change', value as Record<string, unknown> | null)
  }

  /** The object now: `item` waits for the next update, a handler may run before it. */
  function current(): Record<string, unknown> {
    return isRecord(value) ? value : {}
  }

  function setField(key: string, v: unknown) {
    send(withField(current(), key, v))
  }

  function pick(tag: string | null) {
    if (!union) return
    send(tag === null ? null : switchVariant(union, current(), tag))
  }
</script>

<div class="of" {id} class:invalid>
  {#if union}
    <div class="of-pick">
      <VariantPicker {union} value={variant?.value} none={nullable} on:change={e => pick(e.detail)} />
    </div>
  {/if}
  <FieldGrid
    fields={shown}
    {item}
    {id}
    {issues}
    {at}
    {fold}
    bind:incomplete
    on:change={e => setField(e.detail.key, e.detail.value)}
    on:keydown
  />
  {#if extra.length}
    <div class="fhelp">Kept as is: {extra.map(k => `${k}=${fmtValue(item[k])}`).join('  ')}</div>
  {/if}
</div>

<style>
  .of { display: flex; flex-direction: column; gap: var(--s3); min-width: 0; }
  .of.invalid { border-left: 2px solid var(--red); padding-left: var(--s3); }
</style>
