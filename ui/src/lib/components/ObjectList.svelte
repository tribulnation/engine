<!--
  Input for a list of objects: one row per item, each with an input per field of the item
  (`FieldGrid`, so a `MarketSpec` field gets its picker, a number its number input, and
  so on, nesting lists of objects too), with add and remove buttons. A row is a card, or,
  inside another row's card, a quiet group by a rule on its left. Clearing a field
  leaves it out of its item, so it takes its default; keys the fields don't cover are
  kept as they are and listed under the row. An item that isn't an object is kept and
  shown as JSON. Empty rows are left out of the value until they are filled in. With
  `issues`, each input shows its own, by its item's index in the value. For a list of a
  tagged union (`union`), each row's header picks its variant (a new row starts on the
  first) and its inputs are that variant's fields; the tag is sent in every item, and
  switching keeps the fields the variants share.
-->
<script lang="ts">
  import { createEventDispatcher, getContext, setContext } from 'svelte'
  import type { FormField, FormUnion } from '$lib/types'
  import { fmtValue, isRecord, listItems, ownIssue, switchVariant, variantOf, variantPath, withField } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import FieldGrid from './FieldGrid.svelte'
  import VariantPicker from './VariantPicker.svelte'

  /** An array of items; anything else is empty */
  export let value: unknown = undefined
  /** Fields of each item; for a list of a tagged union, unused */
  export let fields: FormField[] = []
  /** For a list of a tagged union: each item's variants */
  export let union: FormUnion | null = null
  export let id: string
  export let invalid = false
  /** Out: a number or JSON input of some row holds unfinished text */
  export let incomplete = false
  /** Validation issues by `loc` path */
  export let issues: Issues = {}
  /** This list's `loc` path: empty for the root; null for none (in an empty row), so no issues */
  export let path: string | null = ''
  /** What one item is called, e.g. `maker` */
  export let noun = 'item'

  /** Rows inside another list's row are quiet groups: no card in a card. */
  const NESTED = 'object-list:nested'
  const nested = getContext(NESTED) === true
  setContext(NESTED, true)

  type Row = {
    /** Stable identity for keyed `each` blocks */
    uid: number
    value: unknown
  }

  const dispatch = createEventDispatcher<{ change: unknown[] }>()

  let next = 0
  let rows: Row[] = []
  /** The last value sent, to tell it apart from a new value set from outside. */
  let sent: unknown = undefined
  /** Rows with an input holding unfinished text, by uid */
  let drafts: Record<number, boolean> = {}

  $: if (value !== sent) rows = toRows(value)
  $: incomplete = Object.values(drafts).some(Boolean)

  function toRows(v: unknown): Row[] {
    return Array.isArray(v) ? v.map(x => ({ uid: next++, value: x })) : []
  }

  function emit() {
    rows = rows
    sent = listItems(rows.map(r => r.value), union?.tag)
    value = sent
    dispatch('change', sent as unknown[])
  }

  function add() {
    const first = union?.variants[0]
    rows = [...rows, { uid: next++, value: first ? { [union!.tag]: first.value } : {} }]
  }

  function remove(uid: number) {
    rows = rows.filter(r => r.uid !== uid)
    delete drafts[uid]
    drafts = drafts
    emit()
  }

  function setField(r: Row, key: string, v: unknown) {
    r.value = withField(isRecord(r.value) ? r.value : {}, key, v)
    emit()
  }

  /** Switch a row to another variant: the inputs it loses drop their unfinished text (`FieldGrid`). */
  function pick(r: Row, tag: string | null) {
    if (!union || tag === null) return
    r.value = switchVariant(union, r.value, tag)
    emit()
  }

  /** An item's fields: its variant's for a tagged union (none before one is picked). */
  function fieldsOf(item: unknown): FormField[] {
    return union ? variantOf(union, item)?.fields ?? [] : fields
  }

  /** Each row's index in the value sent, which leaves empty rows out; null for an empty row. */
  $: indexes = rowIndexes(rows)
  function rowIndexes(rs: Row[]): (number | null)[] {
    let n = 0
    return rs.map(r => listItems([r.value], union?.tag).length ? n++ : null)
  }

  /** Keys of an item that no field covers (a tagged union's tag aside). */
  function unknownKeys(item: Record<string, unknown>, fs: FormField[]): string[] {
    return Object.keys(item).filter(k => k !== union?.tag && !fs.some(f => f.key === k))
  }
</script>

<div class="ol" {id} class:nested class:invalid={invalid && !incomplete}>
  {#each rows as r, i (r.uid)}
    {@const at = indexes[i] === null || path === null ? null : path ? `${path}.${indexes[i]}` : `${indexes[i]}`}
    {@const own = ownIssue(issues, at, union, r.value)}
    <div class="ol-row">
      <div class="ol-hdr">
        <span class="ol-n">{noun} {i + 1}</span>
        {#if union && isRecord(r.value)}
          <VariantPicker {union} label="Item {i + 1} {union.tag}" value={r.value[union.tag]} invalid={!!own} on:change={e => pick(r, e.detail)} />
        {/if}
        <div class="spacer"></div>
        <button type="button" class="btn ghost icon ol-remove" aria-label="Remove {noun} {i + 1}" title="Remove this {noun}" on:click={() => remove(r.uid)}>✕</button>
      </div>
      {#if own}<div class="ferr">{own}</div>{/if}
      {#if isRecord(r.value)}
        {@const item = r.value}
        {@const fs = fieldsOf(item)}
        {@const extra = unknownKeys(item, fs)}
        <div class="ol-fields">
          <FieldGrid
            fields={fs}
            {item}
            id="{id}-{r.uid}"
            {issues}
            at={variantPath(union, at, item)}
            bind:incomplete={drafts[r.uid]}
            on:change={e => setField(r, e.detail.key, e.detail.value)}
            on:keydown
          />
        </div>
        {#if extra.length}
          <div class="fhelp">Kept as is: {extra.map(k => `${k}=${fmtValue(item[k])}`).join('  ')}</div>
        {/if}
      {:else}
        <div class="mono ol-raw" title="Not an object: kept as is">{fmtValue(r.value)}</div>
      {/if}
    </div>
  {/each}
  <div>
    <button type="button" class="btn ol-add" on:click={add}>+ Add{noun === 'item' ? '' : ` ${noun}`}</button>
  </div>
</div>

<style>
  .ol { display: flex; flex-direction: column; gap: var(--s3); }
  .ol-row {
    border: 1px solid var(--border); border-radius: var(--r);
    padding: var(--s2) var(--s3) var(--s3);
  }
  .ol.invalid .ol-row { border-color: var(--red); }
  /* Inside a card: a quiet group, set off by a rule on its left. */
  .ol.nested > .ol-row {
    border: none; border-left: 2px solid var(--border); border-radius: 0;
    padding: 0 0 0 var(--s3);
  }
  .ol.nested.invalid > .ol-row { border-left-color: var(--red); }
  .ol-hdr { display: flex; align-items: center; gap: var(--s2); min-height: 28px; }
  .ol-hdr + .ol-fields, .ol-hdr + .ferr { margin-top: var(--s2); }
  .ol-n { font-size: var(--fs-sm); font-weight: 600; color: var(--text-2); white-space: nowrap; }
  .ol-n::first-letter { text-transform: uppercase; }
  .ol-remove { height: 28px; flex-shrink: 0; color: var(--text-3); }
  .ol-add { color: var(--text-2); }
  @media (max-width: 720px) {
    /* The variant picker takes its own line under the item's name. */
    .ol-hdr { flex-wrap: wrap; }
    .ol-hdr > :global(.vp) { order: 3; flex: 1 1 100%; display: flex; }
    .ol-remove { width: 40px; height: 40px; }
    .ol-add { height: 40px; }
  }
  .ol-raw { font-size: var(--fs-sm); color: var(--text-2); word-break: break-all; }
</style>
