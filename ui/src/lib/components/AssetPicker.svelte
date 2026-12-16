<!--
  Input for an `AssetId` param: a catalogue asset ID such as `bitcoin`. The ID can be typed,
  or picked by searching the catalogue by name or symbol (`Browse`), assets the accounts
  trade first.

  A catalogued ID shows its icon before the input and its name on a line under it
  (`Bitcoin · BTC`, the same place as a market's name). An ID the catalogue doesn't have
  (the sim's `btc`) stays as typed, with a quiet note under it: it is never refused here.
  An empty input asks to pick one; the shape of the ID is on its hover.
-->
<script lang="ts">
  import { createEventDispatcher, onDestroy } from 'svelte'
  import SearchList from './SearchList.svelte'
  import CatalogueIcon from './CatalogueIcon.svelte'
  import { describeError } from '$lib/api'
  import { ASSET_ID, assetLabel, loadAsset, searchAssets } from '$lib/assets'
  import type { AssetEntry } from '$lib/assets'

  export let value = ''
  export let id: string | undefined = undefined
  /** An ID shown while empty (a default); without one the input asks to pick. */
  export let placeholder: string | undefined = undefined
  export let invalid = false

  /** Wait this long after a keystroke before searching. */
  const DEBOUNCE_MS = 150

  const dispatch = createEventDispatcher<{ change: string }>()

  let alive = true
  onDestroy(() => {
    alive = false
    clearTimeout(timer)
  })

  function setValue(next: string) {
    value = next
    dispatch('change', next)
  }

  // The ID's catalogue entry: undefined while unknown, null when the catalogue lacks it. An
  // ID not shaped like one isn't looked up, and a failed lookup leaves the ID as typed.
  let named: AssetEntry | null | undefined = undefined
  $: lookUp(value)
  function lookUp(asset: string) {
    named = undefined
    if (!ASSET_ID.test(asset)) return
    loadAsset(asset).then(a => { if (alive && asset === value) named = a }).catch(() => {})
  }

  let open = false
  let query = ''
  let results: AssetEntry[] = []
  let searching = false
  let error: string | null = null
  let timer: ReturnType<typeof setTimeout> | undefined
  /** The latest search: an older one answering late is dropped */
  let latest = 0

  $: if (open) schedule(query)
  function schedule(q: string) {
    clearTimeout(timer)
    searching = true
    timer = setTimeout(() => search(q), q ? DEBOUNCE_MS : 0)
  }

  async function search(q: string) {
    const n = ++latest
    try {
      const found = await searchAssets(q)
      if (alive && n === latest) {
        results = found
        error = null
      }
    } catch (e) {
      if (alive && n === latest) error = describeError(e)
    } finally {
      if (alive && n === latest) searching = false
    }
  }

  function openPicker() {
    query = ''
    results = []
    error = null
    open = true
  }

  function close() {
    open = false
    clearTimeout(timer)
  }

  function pick(asset: AssetEntry) {
    setValue(asset.id)
    close()
  }

  function traded(asset: AssetEntry): string {
    return asset.accounts.length ? `Traded on ${asset.accounts.join(', ')}` : 'No account trades it'
  }
</script>

<div class="ap">
  <div class="ap-row">
    <span class="ap-icon" title={named ? assetLabel(named) : undefined}>
      {#if named}<CatalogueIcon src={named.icon} label={named.symbol} />{:else}<span class="ap-noicon" aria-hidden="true"></span>{/if}
    </span>
    <input
      {id}
      class="fi mono"
      class:words={placeholder === undefined}
      class:invalid
      type="text"
      spellcheck="false"
      autocomplete="off"
      title="Type a catalogue asset ID (e.g. bitcoin) or browse"
      placeholder={placeholder ?? 'Pick an asset'}
      {value}
      on:input={e => setValue(e.currentTarget.value)}
      on:keydown
    />
    <button
      type="button"
      class="btn ap-toggle"
      class:open
      aria-expanded={open}
      on:click={() => (open ? close() : openPicker())}
    >{open ? 'Close' : 'Browse'}</button>
  </div>
  {#if named}
    <div class="ap-named">{named.name}{#if named.symbol.toLowerCase() !== named.name.toLowerCase()}<span class="ap-dot">·</span>{named.symbol}{/if}</div>
  {:else if named === null}
    <div class="ap-named ap-unknown">Not in the catalogue: kept as typed</div>
  {/if}

  {#if open}
    <div class="ap-panel">
      {#if error}
        <div class="ap-note ap-error">Could not search the catalogue: {error}. You can still type the ID.</div>
      {/if}
      <SearchList
        items={results}
        terms={a => [a.symbol, a.name, a.id]}
        key={a => a.id}
        ranked={false}
        pending={searching}
        bind:query
        placeholder="Search assets by name or symbol (e.g. Bitcoin, BTC)…"
        on:select={e => pick(e.detail)}
        on:cancel={close}
        let:item
      >
        <CatalogueIcon src={item.icon} label={item.symbol} />
        <span class="ap-name">{item.name}</span>
        <span class="ap-desc">{item.symbol}</span>
        <span class="ap-id" title={traded(item)}>{item.id}</span>
      </SearchList>
    </div>
  {/if}
</div>

<style>
  .ap-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
  .ap-row > .fi { flex: 1 1 150px; width: auto; max-width: 22rem; min-width: 0; }
  .ap-icon { display: inline-flex; flex-shrink: 0; }
  .ap-noicon { width: 18px; height: 18px; border-radius: 50%; border: 1px dashed var(--border-strong); }
  .ap-named { font-size: var(--fs-sm); color: var(--text-2); margin-top: 4px; padding-left: 24px; }
  .ap-unknown { color: var(--text-3); }
  .ap-dot { color: var(--text-3); padding: 0 5px; }
  .ap-toggle { height: 34px; flex-shrink: 0; color: var(--text-2); }
  @media (max-width: 720px) {
    .ap-toggle { height: 40px; }
  }
  .ap-toggle:hover, .ap-toggle.open { color: var(--text); border-color: var(--border-strong); }

  .ap-panel {
    margin-top: 6px; padding: var(--s2);
    background: var(--bg); border: 1px solid var(--border-strong); border-radius: var(--r);
  }
  .ap-note { padding: 6px var(--s2); font-size: var(--fs-sm); color: var(--text-3); }
  .ap-error { color: var(--red); }
  .ap-name { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 3em; }
  .ap-desc { color: var(--text-3); font-size: var(--fs-sm); flex-shrink: 0; }
  .ap-id {
    margin-left: auto; padding-left: var(--s2); flex-shrink: 0;
    font-family: var(--mono); font-size: var(--fs-label); color: var(--text-3);
  }
</style>
