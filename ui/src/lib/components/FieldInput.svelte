<!--
  Input for one param field, by its type: a toggle, a segmented control (an enum's value is
  sent as text, as a select would), a number or text input, an asset picker, a
  market picker, a list of market params (`MarketList`), a list of objects (`ObjectList`)
  or a nested object (`ObjectFields`), both of which use this component for each of their
  fields (and pick the variant of a tagged union, then show its fields), or a JSON editor
  (`JsonInput`). A decimal is a number input that keeps the text,
  so it is sent as a string with its digits. Fires `change` with the new value;
  `incomplete` is true while a number or JSON input (here or further down) holds text that
  isn't one yet. A nested model of many optional fields (a process's `params`) shows only
  what is set, the rest behind one expander (`isFoldable`, `FieldGrid`). `issues` and `path` (the field's `loc` path) put validation issues on the
  inputs of groups further down.
-->
<script lang="ts">
  import { createEventDispatcher, getContext } from 'svelte'
  import type { FormField } from '$lib/types'
  import { fieldPlaceholder, placeholderIsWords, fieldUnit, isFoldable, isNested, itemNoun, labelText, nestedFields, PRUNED_FORM } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import AssetPicker from './AssetPicker.svelte'
  import JsonInput from './JsonInput.svelte'
  import MarketPicker from './MarketPicker.svelte'
  import MarketSpecInput from './MarketSpecInput.svelte'
  import MarketList from './MarketList.svelte'
  import ObjectList from './ObjectList.svelte'
  import ObjectFields from './ObjectFields.svelte'
  import Segmented from './Segmented.svelte'

  export let field: FormField
  export let value: unknown = undefined
  export let id: string
  export let invalid = false
  /** Out: a number input holds text that isn't a number */
  export let incomplete = false
  /** Validation issues by `loc` path, for the inputs of a group */
  export let issues: Issues = {}
  /** This field's `loc` path; null for none (in an empty row), so its groups show no issues */
  export let path: string | null = null
  /** A toggle says this beside it (the field's name, where no label stands above); else On or Off */
  export let inline: string | undefined = undefined

  const dispatch = createEventDispatcher<{ change: unknown }>()
  /** Blank inputs of a nested object show what they send as: its field's default when pruned. */
  const pruned = getContext(PRUNED_FORM) === true

  // Raw text of a number input, so in-progress input like "-" or "1." isn't clobbered
  // by the parsed (possibly null) value on every keystroke.
  let draft: string | undefined = undefined

  $: f = field
  $: isNumber = f.type === 'number' || f.type === 'integer'
  $: unit = fieldUnit(f)
  $: if (isNumber) incomplete = !!draft?.trim() && value == null
  $: checked = value === undefined ? !!f.default : !!value
  function set(v: unknown) {
    value = v
    dispatch('change', v)
  }

  function onNumber(raw: string) {
    draft = raw
    const n = raw.trim() === '' ? NaN : Number(raw.trim())
    set(isNaN(n) ? null : f.decimal ? raw.trim() : n)
  }
</script>

{#if f.type === 'boolean'}
  <label class="fi-bool-row">
    <input type="checkbox" {id} class="fi-bool" class:invalid {checked} on:change={e => set(e.currentTarget.checked)} />
    <span class="fi-bool-label">{inline ?? (checked ? 'On' : 'Off')}</span>
  </label>
{:else if f.type === 'enum'}
  <Segmented
    {id}
    label={labelText(f)}
    options={f.enum}
    none={!f.required && f.default === null}
    {invalid}
    value={value ?? f.default}
    on:change={e => set(e.detail == null ? '' : String(e.detail))}
  />
{:else if isNumber}
  <!--
    type="text" on purpose: number inputs report "" for in-progress input like "-",
    and their spinners and wheel stepping can silently nudge values.
  -->
  <div class="fi-num" class:has-unit={!!unit}>
    <input
      {id}
      class="fi mono"
      class:words={placeholderIsWords(f)}
      class:invalid
      type="text"
      inputmode={f.type === 'integer' ? 'numeric' : 'decimal'}
      placeholder={fieldPlaceholder(f)}
      value={draft ?? (value != null ? String(value) : '')}
      on:input={e => onNumber(e.currentTarget.value)}
      on:keydown
    />
    {#if unit}<span class="fi-unit" title={unit.title}>{unit.unit}</span>{/if}
  </div>
{:else if f.type === 'market-spec'}
  <MarketSpecInput
    {id}
    {invalid}
    placeholder={f.default}
    {value}
    on:change={e => set(e.detail)}
    on:keydown
  />
{:else if f.item}
  <MarketList
    {id}
    item={f.item}
    keyed={f.type === 'object'}
    {invalid}
    {value}
    on:change={e => set(e.detail)}
  />
{:else if f.json}
  <JsonInput
    {id}
    {invalid}
    list={f.type === 'array'}
    placeholder={f.default != null ? JSON.stringify(f.default) : ''}
    {value}
    bind:incomplete
    on:change={e => set(e.detail)}
  />
{:else if f.union}
  {#if f.type === 'array'}
    <ObjectList
      {id}
      noun={itemNoun(f.title)}
      union={f.union}
      {invalid}
      {value}
      {issues}
      {path}
      bind:incomplete
      on:change={e => set(e.detail)}
      on:keydown
    />
  {:else}
    <ObjectFields
      {id}
      union={f.union}
      nullable={!f.required && f.default === null}
      {invalid}
      {value}
      {issues}
      {path}
      bind:incomplete
      on:change={e => set(e.detail)}
      on:keydown
    />
  {/if}
{:else if isNested(f)}
  <ObjectFields
    {id}
    fields={pruned ? nestedFields(f) : f.fields}
    fold={isFoldable(f)}
    {invalid}
    {value}
    {issues}
    {path}
    bind:incomplete
    on:change={e => set(e.detail)}
    on:keydown
  />
{:else if f.fields}
  <ObjectList
    {id}
    noun={itemNoun(f.title, f.itemTitle)}
    fields={f.fields}
    {invalid}
    {value}
    {issues}
    {path}
    bind:incomplete
    on:change={e => set(e.detail)}
    on:keydown
  />
{:else if f.type === 'asset'}
  <AssetPicker
    {id}
    {invalid}
    placeholder={f.default != null ? String(f.default) : undefined}
    value={value != null ? String(value) : ''}
    on:change={e => set(e.detail)}
    on:keydown
  />
{:else if f.type === 'account' || f.type === 'exchange' || f.type === 'market'}
  <MarketPicker
    {id}
    stop={f.type}
    {invalid}
    placeholder={f.default != null ? String(f.default) : undefined}
    value={value != null ? String(value) : ''}
    on:change={e => set(e.detail)}
    on:keydown
  />
{:else}
  <input
    {id}
    class="fi"
    class:mono={!!f.hint}
    class:words={placeholderIsWords(f)}
    class:invalid
    type="text"
    placeholder={fieldPlaceholder(f)}
    title={f.hint ? `Looks like ${f.hint}` : undefined}
    value={value != null ? String(value) : ''}
    on:input={e => set(e.currentTarget.value)}
    on:keydown
  />
{/if}
