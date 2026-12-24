<!-- An entity's facets as underlined tabs. The underline slides to the picked tab. Left and Right move between tabs.
     Tabs given icons (and counts) share a phone's width, icon over label; tabs of words alone stay a quiet row: on a
     phone each is padded to a thumb's width, and the underline stays as wide as its word.
     Bind `value` to a `queryParam` so the tab is in the URL. -->
<script lang="ts" context="module">
  import type { IconName } from './icons'

  export type Tab = {
    id: string
    label: string
    icon?: IconName
    /** A count pill beside the label; left out when undefined */
    count?: number
  }
</script>

<script lang="ts">
  import { onMount, tick } from 'svelte'
  import Icon from './Icon.svelte'
  import { T } from './motion'

  export let tabs: Tab[]
  /** The picked tab's id */
  export let value: string
  /** What the tabs are of, for screen readers: "Task" */
  export let label: string

  let list: HTMLElement
  let bar = { x: 0, w: 0 }
  /** The underline slides only when another tab was picked: not on first paint, nor when a count lands and widens a tab. */
  let slides = false
  let shown = value
  let timer: ReturnType<typeof setTimeout> | undefined

  async function place() {
    await tick()
    const on = list?.querySelector<HTMLElement>('[aria-selected="true"]')
    if (!on) return
    // Under the word, not under the padding that makes a short word a full target.
    const css = getComputedStyle(on)
    const [l, r] = list.classList.contains('plain') ? [parseFloat(css.paddingLeft) || 0, parseFloat(css.paddingRight) || 0] : [0, 0]
    bar = { x: on.offsetLeft + l, w: Math.max(1, on.offsetWidth - l - r) }
  }
  $: tabs, place()
  $: pick(value)
  function pick(to: string) {
    if (to !== shown && list) {
      slides = true
      clearTimeout(timer)
      timer = setTimeout(() => { slides = false }, T.move + 40)
    }
    shown = to
    void place()
  }

  onMount(() => {
    // The list keeps its width when a tab's own changes (its count lands, the font arrives): the tabs are watched too.
    const seen = new ResizeObserver(() => place())
    seen.observe(list)
    for (const tab of list.querySelectorAll('[role="tab"]')) seen.observe(tab)
    return () => {
      seen.disconnect()
      clearTimeout(timer)
    }
  })

  function onKey(e: KeyboardEvent) {
    const i = tabs.findIndex(t => t.id === value)
    const to = e.key === 'ArrowRight' ? (i + 1) % tabs.length
      : e.key === 'ArrowLeft' ? (i - 1 + tabs.length) % tabs.length
      : e.key === 'Home' ? 0
      : e.key === 'End' ? tabs.length - 1
      : -1
    if (to < 0) return
    e.preventDefault()
    value = tabs[to].id
    tick().then(() => list.querySelector<HTMLElement>('[aria-selected="true"]')?.focus())
  }
</script>

<!-- svelte-ignore a11y-interactive-supports-focus -->
<div class="tabs" class:plain={tabs.every(t => !t.icon)} role="tablist" aria-label={label} bind:this={list} on:keydown={onKey}>
  {#each tabs as t (t.id)}
    <button
      class="tab" class:on={value === t.id} role="tab" id="tab-{t.id}"
      aria-selected={value === t.id} tabindex={value === t.id ? 0 : -1}
      on:click={() => { value = t.id }}
    >
      {#if t.icon}<Icon name={t.icon} size={15} />{/if}
      <span>{t.label}</span>
      {#if t.count !== undefined}<span class="c">{t.count}</span>{/if}
    </button>
  {/each}
  <span class="bar" class:slides style="transform: translateX({bar.x}px) scaleX({bar.w})" aria-hidden="true"></span>
</div>

<style>
  .tabs { position: relative; display: flex; gap: 4px; border-bottom: 1px solid var(--border); margin-bottom: 14px; }
  .tab {
    display: inline-flex; align-items: center; gap: 7px; height: 40px; padding: 0 12px;
    font-size: 13px; font-weight: 500; color: var(--muted); transition: color var(--t-fast);
  }
  .tab :global(.icon) { color: var(--muted-2); transition: color var(--t-fast); }
  .tab:hover, .tab.on { color: var(--text); }
  .tab.on :global(.icon) { color: var(--accent-text); }
  .c {
    font-family: var(--font-data); font-size: 11px; padding: 0 6px; height: 17px; border-radius: 999px;
    background: var(--surface-2); color: var(--muted); display: inline-flex; align-items: center; font-variant-numeric: tabular-nums;
  }
  .bar { position: absolute; left: 0; bottom: -1px; width: 1px; height: 2px; background: var(--accent); transform-origin: left; pointer-events: none; }
  .bar.slides { transition: transform var(--t-move) var(--ease-out); }
  .plain { gap: 20px; margin-top: 24px; margin-bottom: 16px; }
  .plain .tab { height: 36px; padding: 0; font-weight: 400; }
  @media (max-width: 768px) {
    .tabs:not(.plain) { gap: 0; }
    /* A short word keeps its place and its underline; the tab around it is a thumb wide. */
    .plain { gap: 0; }
    .plain .tab { height: 44px; min-width: 40px; padding: 0 10px; }
    .plain .tab:first-child { margin-left: -10px; }
    .tabs:not(.plain) .tab { flex: 1; flex-direction: column; gap: 3px; height: 56px; padding: 0 2px; font-size: 12px; justify-content: center; position: relative; }
    .tab :global(.icon) { width: 18px; height: 18px; }
    .tabs:not(.plain) .c { position: absolute; top: 4px; left: calc(50% + 8px); font-size: 11.5px; padding: 0 5px; }
  }
</style>
