<!-- A list's search box: magnifier, text, and a button to clear it; Esc clears too. Bind `value` to a `queryParam` so
     the search is in the URL. With `main` it is the page's own filter: it takes the row's width, and "/" puts the
     cursor in it from anywhere on the page. -->
<script lang="ts">
  import Icon from './Icon.svelte'

  export let value: string
  /** Not shown on the page's own filter, which needs no words */
  export let placeholder = 'Search'
  /** What it searches, for screen readers: "Search tasks" */
  export let label: string
  /** The page's one filter: as wide as its row, reached with "/" */
  export let main = false

  let input: HTMLInputElement

  function clear() {
    value = ''
    input.focus()
  }

  function onKey(e: KeyboardEvent) {
    if (!main || e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return
    const at = e.target instanceof HTMLElement ? e.target : null
    if (at?.closest('input, textarea, select, [contenteditable="true"], [aria-modal="true"]')) return
    e.preventDefault()
    input.focus()
    input.select()
  }
</script>

<svelte:window on:keydown={onKey} />

<label class="search" class:main>
  <Icon name="magnifying-glass" size={14} />
  <input
    bind:this={input} bind:value type="text" inputmode="search" enterkeyhint="search" autocomplete="off" spellcheck="false"
    placeholder={main ? undefined : placeholder} aria-label={label} data-find={main ? '' : undefined}
    on:keydown={e => { if (e.key === 'Escape' && value) { e.stopPropagation(); clear() } }}
  />
  {#if value}<button class="x" type="button" aria-label="Clear the search" on:click={clear}><Icon name="x" size={12} /></button>{/if}
</label>

<style>
  .search {
    display: flex; align-items: center; gap: 8px; height: 34px; padding: 0 4px 0 10px; flex: 1 1 200px; max-width: 320px;
    background: var(--surface-2); border: 1px solid var(--border); border-radius: var(--radius); color: var(--muted-2);
    transition: border-color var(--t-fast), box-shadow var(--t-fast);
  }
  .search.main { max-width: none; min-width: 0; height: 32px; }
  .search:focus-within { border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-soft); }
  input { flex: 1; min-width: 0; align-self: stretch; border: 0; background: none; outline: 0; color: var(--text); font: inherit; font-size: 13px; }
  input::placeholder { color: var(--muted); }
  .x { width: 24px; height: 24px; flex: none; display: inline-flex; align-items: center; justify-content: center; border-radius: 50%; color: var(--muted-2); }
  .x:hover { background: var(--border); color: var(--text); }
  @media (max-width: 768px) {
    /* 40 px inside the border: the field itself is a full target. */
    .search, .search.main { height: 42px; max-width: none; flex-basis: 100%; }
    .search.main { flex-basis: 0; }
    input { font-size: 16px; }
    .x { width: 40px; height: 40px; border-radius: var(--radius); }
  }
</style>
