<!--
  Input for a list, set or dict of market params (`AccountId`, `ExchangeId`, `MarketId` or
  `MarketSpec`): one picker row per item, with add and remove buttons. With `keyed`, each
  row also has a key, and the value is an object by key. Blank rows (and keyless ones) are
  left out of the value until they are filled in.
-->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import MarketPicker from './MarketPicker.svelte'
  import MarketSpecInput from './MarketSpecInput.svelte'
  import type { MarketFieldType } from '$lib/types'

  /** An array of items, or with `keyed` an object of them; anything else is empty */
  export let value: unknown = ''
  export let item: MarketFieldType
  /** Edit a dict: rows have keys and the value is an object */
  export let keyed = false
  export let id: string | undefined = undefined
  export let invalid = false

  type Row = {
    /** Stable identity for keyed `each` blocks */
    uid: number
    key: string
    value: unknown
  }

  const dispatch = createEventDispatcher<{ change: unknown[] | Record<string, unknown> }>()

  let next = 0
  let rows: Row[] = []
  /** The last value sent, to tell it apart from a new value set from outside. */
  let sent: unknown = undefined

  $: if (value !== sent) rows = toRows(value)

  function row(key: string, value: unknown): Row {
    return { uid: next++, key, value }
  }

  function toRows(v: unknown): Row[] {
    if (Array.isArray(v)) return v.map(x => row('', x))
    if (keyed && typeof v === 'object' && v !== null) {
      return Object.entries(v).map(([k, x]) => row(k, x))
    }
    return []
  }

  function blank(v: unknown): boolean {
    return v === '' || v === null || v === undefined
  }

  function emit() {
    rows = rows
    const filled = rows.filter(r => !blank(r.value))
    sent = keyed
      ? Object.fromEntries(filled.filter(r => r.key.trim() !== '').map(r => [r.key.trim(), r.value]))
      : filled.map(r => r.value)
    value = sent
    dispatch('change', sent as unknown[] | Record<string, unknown>)
  }

  function add() {
    rows = [...rows, row('', '')]
  }

  function remove(uid: number) {
    rows = rows.filter(r => r.uid !== uid)
    emit()
  }

  function setRow(r: Row, v: unknown) {
    r.value = v
    emit()
  }

  /** Props of a row's editor: a `MarketSpecInput` takes any value, a picker a string. */
  function editorProps(v: unknown): Record<string, unknown> {
    if (item === 'market-spec') return { value: v }
    return { stop: item, value: v != null ? String(v) : '' }
  }

  function setKey(r: Row, key: string) {
    r.key = key
    emit()
  }
</script>

<div class="ml" {id}>
  {#each rows as r, i (r.uid)}
    <svelte:component
      this={item === 'market-spec' ? MarketSpecInput : MarketPicker}
      {...editorProps(r.value)}
      {invalid}
      on:change={e => setRow(r, e.detail)}
    >
      <svelte:fragment slot="before">
        {#if keyed}
          <input
            class="fi mono ml-key"
            type="text"
            placeholder="key"
            aria-label="Key of item {i + 1}"
            value={r.key}
            on:input={e => setKey(r, e.currentTarget.value)}
          />
        {/if}
      </svelte:fragment>
      <button
        slot="after"
        type="button"
        class="btn ghost icon ml-remove"
        aria-label="Remove item {i + 1}"
        on:click={() => remove(r.uid)}
      >✕</button>
    </svelte:component>
  {/each}
  <div>
    <button type="button" class="btn ml-add" on:click={add}>+ Add {item === 'market-spec' ? 'market' : item}</button>
  </div>
</div>

<style>
  .ml { display: flex; flex-direction: column; gap: 6px; }
  :global(.ml .ml-key) { flex: 0 0 120px; }
  .ml-remove { height: 34px; flex-shrink: 0; }
  .ml-add { color: var(--text-2); }
  @media (max-width: 720px) {
    .ml-remove { height: 40px; width: 40px; }
    .ml-add { height: 40px; }
  }
</style>
