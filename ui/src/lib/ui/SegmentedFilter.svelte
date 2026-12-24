<!-- One filter of a list as a segmented control with a count on each choice ("All 20 · Failed 2 · Running 15").
     Arrow keys move the choice. Bind `value` to a `queryParam` so the filter is in the URL. -->
<script lang="ts" context="module">
  import type { IconName } from './icons'

  export type FilterOption = {
    id: string
    label: string
    /** How many rows the choice shows; left out when undefined */
    count?: number
    /** Colours the count: `bad` for a count of failures */
    tone?: 'bad' | 'warn'
    /** An icon before the label: who or what the choice is */
    icon?: IconName
  }
</script>

<script lang="ts">
  import { tick } from 'svelte'
  import Icon from './Icon.svelte'

  export let options: FilterOption[]
  /** The picked option's id */
  export let value: string
  /** What is being filtered, for screen readers: "Status" */
  export let label: string

  let group: HTMLElement

  function onKey(e: KeyboardEvent) {
    const i = options.findIndex(o => o.id === value)
    const step = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0
    if (!step) return
    e.preventDefault()
    value = options[(i + step + options.length) % options.length].id
    tick().then(() => group.querySelector<HTMLElement>('[aria-checked="true"]')?.focus())
  }
</script>

<!-- svelte-ignore a11y-interactive-supports-focus -->
<div class="sf" role="radiogroup" aria-label={label} bind:this={group} on:keydown={onKey}>
  {#each options as o (o.id)}
    <button class="opt" class:on={value === o.id} role="radio" aria-checked={value === o.id} tabindex={value === o.id ? 0 : -1} on:click={() => { value = o.id }}>
      {#if o.icon}<Icon name={o.icon} size={13} />{/if}{o.label}{#if o.count !== undefined}<span class="c {o.tone ?? ''}">{o.count}</span>{/if}
    </button>
  {/each}
</div>

<style>
  .sf { display: inline-flex; padding: 2px; background: var(--surface-2); border: 1px solid var(--border); border-radius: var(--radius); }
  .opt {
    height: 28px; padding: 0 11px; border-radius: var(--radius); white-space: nowrap;
    display: inline-flex; align-items: center; gap: 6px;
    font-size: 12.5px; font-weight: 500; color: var(--muted);
    transition: background-color var(--t-fast), color var(--t-fast);
  }
  .opt :global(.icon) { color: var(--muted-2); }
  .opt:hover { color: var(--text); }
  .opt.on { background: var(--bg); color: var(--text); box-shadow: inset 0 0 0 1px var(--border-2); }
  .c { font-family: var(--font-data); font-size: 11px; color: var(--muted); font-variant-numeric: tabular-nums; }
  .c.bad { color: var(--red-text); }
  .c.warn { color: var(--yellow-text); }
  @media (max-width: 768px) {
    .sf { display: flex; width: 100%; }
    .opt { height: 40px; flex: 1 1 auto; justify-content: center; padding: 0 6px; }
    .c { font-size: 11.5px; }
  }
</style>
