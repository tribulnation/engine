<!-- A button that opens a short list of actions or pages: a "⋯", or a picker ("Range: 1 h"). Up and Down move, Enter
     picks, Esc closes and gives focus back to the button. -->
<script lang="ts" context="module">
  import type { IconName } from './icons'

  export type MenuItem = {
    id: string
    label: string
    /** A page this item opens: it is a link then, and `select` is not sent */
    href?: string
    icon?: IconName
    /** A destructive action: red */
    danger?: boolean
    disabled?: boolean
    /** The current choice of a picker: marked with a tick */
    checked?: boolean
    /** A rule above this item */
    rule?: boolean
  }
</script>

<script lang="ts">
  import { createEventDispatcher, tick } from 'svelte'
  import Icon from './Icon.svelte'
  import { phone, popIn, popOut } from './motion'

  export let items: MenuItem[]
  /** The button's name: "Actions for quote/btc". Shown on hover, read by screen readers. */
  export let label: string
  /** The button's icon when it has no text */
  export let icon: IconName = 'dots-three'
  /** Text on the button instead of the icon alone: a picker's "Attempt: all" */
  export let text = ''

  const dispatch = createEventDispatcher<{ select: string }>()

  let open = false
  let button: HTMLButtonElement
  let list: HTMLElement
  /** Where the list goes: under the button, or above it when there is more room there; never past the screen's edge */
  let at = { edge: '', left: 0, room: 0, up: false }

  async function show() {
    const r = button.getBoundingClientRect()
    const width = 232
    const [above, below] = [r.top - 12, innerHeight - r.bottom - 12]
    const height = items.length * (phone() ? 44 : 34) + items.filter(i => i.rule).length * 9 + 10
    const up = below < height && above > below
    const edge = up ? `bottom: ${innerHeight - r.top + 4}px` : `top: ${r.bottom + 4}px`
    at = { edge, left: Math.max(8, Math.min(r.right - width, innerWidth - width - 8)), room: up ? above : below, up }
    open = true
    await tick()
    // A picker opens on its current choice, scrolled into view.
    focusItem(Math.max(0, enabled().findIndex(e => e.getAttribute('aria-checked') === 'true')))
  }

  function close(refocus = true) {
    if (!open) return
    open = false
    if (refocus) button.focus()
  }

  function enabled(): HTMLElement[] {
    return [...list.querySelectorAll<HTMLElement>('[role^="menuitem"]:not(:disabled)')]
  }

  function focusItem(i: number) {
    const all = enabled()
    all[(i + all.length) % all.length]?.focus()
  }

  function onKey(e: KeyboardEvent) {
    const all = enabled()
    const i = all.indexOf(document.activeElement as HTMLElement)
    if (e.key === 'ArrowDown') focusItem(i + 1)
    else if (e.key === 'ArrowUp') focusItem(i - 1)
    else if (e.key === 'Home') focusItem(0)
    else if (e.key === 'End') focusItem(all.length - 1)
    else if (e.key === 'Escape') close()
    else if (e.key === 'Tab') return close(false)
    else return
    e.preventDefault()
    e.stopPropagation()
  }

  function pick(item: MenuItem) {
    close()
    dispatch('select', item.id)
  }
</script>

<svelte:window
  on:pointerdown={e => { if (open && e.target instanceof Node && !list.contains(e.target) && !button.contains(e.target)) close(false) }}
  on:scroll={() => close(false)}
  on:resize={() => close(false)}
/>

<button
  bind:this={button} type="button" class={text ? 'pill' : 'iconbtn'} class:set={open}
  aria-label={text ? undefined : label} title={label} aria-haspopup="menu" aria-expanded={open}
  on:click={() => open ? close() : show()}
  on:keydown={e => { if (e.key === 'ArrowDown' && !open) { e.preventDefault(); show() } }}
>
  {#if text}<span>{text}</span><Icon name="caret-down" size={12} />{:else}<Icon name={icon} size={18} />{/if}
</button>

{#if open}
  <!-- svelte-ignore a11y-interactive-supports-focus -->
  <div
    class="menu" role="menu" aria-label={label} bind:this={list}
    style="{at.edge}; left: {at.left}px; max-height: {at.room}px" on:keydown={onKey}
    in:popIn={{ y: at.up ? 6 : -6 }} out:popOut={{ y: at.up ? 6 : -6 }}
  >
    {#each items as item (item.id)}
      {#if item.rule}<hr />{/if}
      <svelte:element
        this={item.href ? 'a' : 'button'} href={item.href} type={item.href ? undefined : 'button'}
        class="item" class:danger={item.danger} class:on={item.checked}
        role={item.checked === undefined ? 'menuitem' : 'menuitemradio'} aria-checked={item.checked}
        disabled={item.href ? undefined : item.disabled} tabindex="-1" on:click={() => item.href ? close(false) : pick(item)}
      >
        {#if item.icon}<Icon name={item.icon} size={15} />{/if}
        <span class="lbl">{item.label}</span>
        {#if item.checked}<Icon name="check" size={14} />{/if}
      </svelte:element>
    {/each}
  </div>
{/if}

<style>
  .pill {
    display: inline-flex; align-items: center; gap: 6px; height: 32px; padding: 0 10px; white-space: nowrap;
    border: 1px solid var(--border); border-radius: var(--radius); font-size: 12.5px; color: var(--text);
    transition: background-color var(--t-fast), border-color var(--t-fast);
  }
  .pill :global(.icon) { color: var(--muted-2); }
  .pill:hover, .pill.set { background: var(--surface-2); border-color: var(--border-2); }
  .iconbtn.set { background: var(--surface-2); color: var(--text-soft); }
  .menu {
    position: fixed; z-index: var(--z-menu); width: 232px; padding: 4px; overflow-y: auto; overscroll-behavior: contain;
    background: var(--surface); border: 1px solid var(--border-2); border-radius: var(--radius); box-shadow: 0 10px 32px var(--shadow-color);
  }
  .item {
    display: flex; align-items: center; gap: 10px; width: 100%; min-height: 34px; padding: 4px 10px; text-align: left;
    font-size: 13px; color: var(--text-soft); border-radius: var(--radius);
  }
  .item :global(.icon) { color: var(--muted-2); }
  .item:hover:not(:disabled), .item:focus-visible { background: var(--row-hover); color: var(--text); outline: 0; }
  .item:disabled { opacity: 0.4; cursor: not-allowed; }
  .item.danger, .item.danger :global(.icon) { color: var(--red-text); }
  .item.on { color: var(--accent-text); }
  .lbl { flex: 1; min-width: 0; }
  hr { border: 0; border-top: 1px solid var(--border); margin: 4px 0; }
  @media (max-width: 768px) {
    .pill { height: 40px; }
    .item { min-height: 44px; font-size: 14.5px; }
  }
</style>
