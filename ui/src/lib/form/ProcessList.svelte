<!-- The engine's processes as a list to pick one from, by name only: what a process does is said by the form it leads
     to, and on hover. With many of them a filter narrows the list. It takes the focus when it shows (`focus`; never
     on a touch screen, where that raises the keyboard), and Enter in the filter takes the first match. A row is a
     link where `href` is given, else a button that says which (`pick`). -->
<script lang="ts">
  import { createEventDispatcher, onMount, tick } from 'svelte'
  import { afterNavigate } from '$app/navigation'
  import type { Process } from '$lib/types'
  import SearchField from '$lib/ui/SearchField.svelte'
  import { listKeys } from '$lib/ui/listKeys'
  import { firstSentence } from './text'

  export let processes: Pick<Process, 'name' | 'description'>[]
  /** Where a row leads; without it a row is a button, and `pick` says which */
  export let href: ((name: string) => string) | null = null
  /** The list's name, for screen readers */
  export let label = 'Processes'
  /** Take the focus when it shows */
  export let focus = false
  /** The page's own filter: "/" goes to it from anywhere */
  export let main = false

  /** From this many processes on, the list has a filter */
  const MANY = 8
  const dispatch = createEventDispatcher<{ pick: string, close: null }>()

  let root: HTMLElement
  let q = ''

  const about = (p: Pick<Process, 'description'>) => firstSentence(p.description).replace(/`/g, '')
  const box = () => root?.querySelector<HTMLInputElement>('input') ?? null

  $: byName = [...processes].sort((a, b) => a.name.localeCompare(b.name))
  $: word = q.trim().toLowerCase()
  // Found by what is in sight: the name.
  $: shown = word ? byName.filter(p => p.name.toLowerCase().includes(word)) : byName

  function enter() {
    if (!focus || !root) return
    if (typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches) return
    if (root.contains(document.activeElement) && document.activeElement !== root) return
    ;(box() ?? root.querySelector<HTMLElement>('.row'))?.focus()
  }
  onMount(() => { void tick().then(enter) })
  // The processes may come in after the page: the focus is taken once there is something to take it.
  let entered = false
  $: if (!entered && byName.length && root) {
    entered = true
    void tick().then(() => { if (document.activeElement === document.body) enter() })
  }
  // The router moves the focus to the top of a page it went to, once it is drawn: taken again after that.
  afterNavigate(() => { if (document.activeElement === document.body) enter() })

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Enter' && e.target === box() && !e.ctrlKey && !e.metaKey) {
      e.preventDefault()
      root.querySelector<HTMLElement>('.row')?.click()
    } else if (e.key === 'Escape' && !q) dispatch('close', null)
  }
</script>

<!-- svelte-ignore a11y-no-static-element-interactions -->
<div class="pl" bind:this={root} on:keydown={onKey}>
  {#if byName.length >= MANY}<div class="find"><SearchField bind:value={q} {main} placeholder="Filter" label="Filter {label.toLowerCase()}" /></div>{/if}
  <ul aria-label={label} use:listKeys={box}>
    {#each shown as p (p.name)}
      <li>
        <svelte:element
          this={href ? 'a' : 'button'} class="row" href={href ? href(p.name) : undefined} type={href ? undefined : 'button'} data-process={p.name}
          title={about(p) || undefined} on:click={() => { if (!href) dispatch('pick', p.name) }}
        >{p.name}</svelte:element>
      </li>
    {/each}
  </ul>
  {#if word && shown.length === 0}<p class="none">No process matches.</p>{/if}
</div>

<style>
  .pl { max-width: 600px; }
  .find { display: flex; margin-bottom: 12px; }
  .find :global(.search) { max-width: none; }
  /* As in the form it leads to, the focus is neutral: red is what is wrong. */
  .find :global(.search:focus-within) { border-color: var(--text); box-shadow: none; }
  .pl :global(:focus-visible) { outline-color: var(--text); }
  ul { list-style: none; border-top: 1px solid var(--border); }
  li { border-bottom: 1px solid var(--border-soft); }
  .row {
    display: block; width: 100%; min-height: 40px; padding: 10px 8px; border: 0; background: none; text-align: left; cursor: pointer;
    color: var(--text); font: 600 13px/20px var(--font-data); text-decoration: none; overflow-wrap: anywhere; transition: background-color var(--t-fast);
  }
  .row:hover { background: var(--row-hover); }
  .row:focus-visible { outline-offset: -2px; }
  .none { padding-top: 12px; font-size: 13px; color: var(--muted); }
  @media (max-width: 768px) {
    .row { min-height: 44px; padding: 12px 4px; }
  }
</style>
