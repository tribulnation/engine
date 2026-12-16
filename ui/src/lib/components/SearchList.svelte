<!--
  A search box over a clickable list. Typing filters and ranks the items; arrows move
  the highlight, Enter picks it and Escape cancels. Rows are rendered by the slot. With
  `ranked` off the items are shown as given: the caller searches by the bound `query`.
-->
<script lang="ts" generics="T">
  import { createEventDispatcher, onMount, tick } from 'svelte'
  import { rankedSearch } from '$lib/search'

  export let items: T[]
  /** Text an item is searched by */
  export let terms: (item: T) => string[]
  /** Unique key of an item */
  export let key: (item: T) => string
  export let placeholder = 'Search…'
  /** Rows rendered at once; narrowing the search reveals the rest */
  export let limit = 100
  /** Filter and rank the items by the query here; off when the caller already did */
  export let ranked = true
  export let query = ''
  /** Said instead of "No matches" while the caller is still searching */
  export let pending = false

  const dispatch = createEventDispatcher<{ select: T, cancel: null }>()

  let active = 0
  let input: HTMLInputElement
  let list: HTMLUListElement

  $: results = ranked ? rankedSearch(items, query, terms) : items
  $: shown = results.slice(0, limit)
  // Items that arrive later (a search answered) can be fewer than the highlight's place.
  $: if (active >= shown.length) active = 0

  onMount(() => input.focus())

  async function move(delta: number) {
    if (shown.length === 0) return
    active = (active + delta + shown.length) % shown.length
    await tick()
    list.querySelector('.active')?.scrollIntoView({ block: 'nearest' })
  }

  function onKeydown(e: KeyboardEvent) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      move(e.key === 'ArrowDown' ? 1 : -1)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      e.stopPropagation()
      if (shown[active] !== undefined) dispatch('select', shown[active])
    } else if (e.key === 'Escape') {
      // Keep the surrounding modal open: only this list is dismissed.
      e.stopPropagation()
      dispatch('cancel', null)
    }
  }
</script>

<div class="sl">
  <input
    bind:this={input}
    bind:value={query}
    class="fi"
    type="text"
    autocomplete="off"
    spellcheck="false"
    {placeholder}
    on:input={() => (active = 0)}
    on:keydown={onKeydown}
  />
  <ul bind:this={list} class="sl-items" role="listbox">
    {#each shown as item, i (key(item))}
      <li role="option" aria-selected={i === active}>
        <button
          type="button"
          class="sl-item"
          class:active={i === active}
          on:click={() => dispatch('select', item)}
          on:mouseenter={() => (active = i)}
        >
          <slot {item} />
        </button>
      </li>
    {:else}
      <li class="sl-note">{pending ? 'Searching…' : 'No matches'}</li>
    {/each}
  </ul>
  {#if results.length > shown.length}
    <div class="sl-note">{results.length - shown.length} more — keep typing to narrow down</div>
  {/if}
</div>

<style>
  .sl { display: flex; flex-direction: column; gap: 6px; }
  .sl-items {
    list-style: none; max-height: 260px; overflow-y: auto;
    display: flex; flex-direction: column; gap: 1px;
  }
  .sl-item {
    width: 100%; display: flex; align-items: center; gap: var(--s2);
    padding: 6px var(--s2); border: none; border-radius: var(--r-sm);
    background: transparent; color: var(--text);
    font-size: var(--fs-md); text-align: left; cursor: pointer; min-width: 0;
  }
  .sl-item.active { background: var(--surface-2); }
  .sl-note { padding: 6px var(--s2); font-size: var(--fs-sm); color: var(--text-3); }
</style>
