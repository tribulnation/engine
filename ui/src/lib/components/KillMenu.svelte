<!--
  Kill a task without its shutdown() (sim only): a popover at the pointer, on the Truth page. It only picks which
  kill; the same dialog as for a stop then says what it does and asks.
-->
<script lang="ts">
  import { createEventDispatcher, onMount } from 'svelte'
  import { act } from '$lib/taskActions'
  import { trapFocus } from '$lib/ui/focus'
  import { popIn, popOut } from '$lib/ui/motion'

  /** `process/id` */
  export let task: string
  /** Pointer position, in viewport pixels */
  export let x: number
  export let y: number

  const dispatch = createEventDispatcher<{ close: void }>()
  const WIDTH = 220

  let el: HTMLDivElement
  let height = 130

  // Clamped to the viewport, with an 8 px margin.
  $: left = typeof window === 'undefined' ? x : Math.max(8, Math.min(x, window.innerWidth - WIDTH - 8))
  $: top = typeof window === 'undefined' ? y : Math.max(8, Math.min(y, window.innerHeight - height - 8))

  onMount(() => {
    height = el.offsetHeight
  })

  function kill(restart: boolean) {
    dispatch('close')
    act(restart ? 'kill' : 'killdown', task)
  }

  function outside(e: MouseEvent) {
    if (el && !el.contains(e.target as Node)) dispatch('close')
  }
</script>

<svelte:window on:keydown={e => { if (e.key === 'Escape') dispatch('close') }} on:mousedown={outside} />

<div
  class="menu" bind:this={el} style="left: {left}px; top: {top}px; width: {WIDTH}px" role="dialog" aria-label="Kill {task}"
  use:trapFocus in:popIn|global out:popOut|global
>
  <div class="key mono">{task}</div>
  <button class="item" data-autofocus on:click={() => kill(true)}>Kill and restart</button>
  <button class="item down" on:click={() => kill(false)}>Kill, stays down</button>
</div>

<style>
  .menu {
    position: fixed; z-index: var(--z-menu);
    background: var(--surface); border: 1px solid var(--border-2); border-radius: var(--radius);
    box-shadow: var(--shadow-pop); padding: var(--s2);
    display: flex; flex-direction: column; gap: 2px;
  }
  .key { font-size: 12.5px; font-weight: 600; padding: 2px var(--s2) var(--s1); overflow-wrap: anywhere; }
  .item {
    display: flex; align-items: center; padding: 0 var(--s2); min-height: 40px; border: none; border-radius: var(--radius);
    background: transparent; color: var(--text); font-size: 13px; cursor: pointer; text-align: left; transition: background var(--t-fast);
  }
  .item:hover, .item:focus-visible { background: var(--surface-2); }
  .down { color: var(--red-text); }
</style>
