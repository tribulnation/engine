<!-- Kill a task without its shutdown() (sim only): a popover at the pointer, shared by the Graph and Truth pages. -->
<script lang="ts">
  import { createEventDispatcher, onMount } from 'svelte'
  import * as api from '$lib/api'

  /** `process/id` */
  export let task: string
  /** Pointer position, in viewport pixels */
  export let x: number
  export let y: number

  const dispatch = createEventDispatcher<{ close: void }>()
  const WIDTH = 280

  let el: HTMLDivElement
  let height = 190
  let busy: boolean | null = null
  let error = ''

  $: process = task.slice(0, task.indexOf('/'))
  $: id = task.slice(task.indexOf('/') + 1)
  // Clamped to the viewport, with an 8 px margin.
  $: left = typeof window === 'undefined' ? x : Math.max(8, Math.min(x, window.innerWidth - WIDTH - 8))
  $: top = typeof window === 'undefined' ? y : Math.max(8, Math.min(y, window.innerHeight - height - 8))

  onMount(() => {
    height = el.offsetHeight
    el.querySelector<HTMLButtonElement>('button.kill')?.focus()
  })

  async function kill(restart: boolean) {
    busy = restart
    error = ''
    try {
      await api.killTask(process, id, restart)
      dispatch('close')
    } catch (e) {
      error = api.describeError(e)
    } finally {
      busy = null
    }
  }

  function outside(e: MouseEvent) {
    if (el && !el.contains(e.target as Node)) dispatch('close')
  }
</script>

<svelte:window on:keydown={e => { if (e.key === 'Escape') dispatch('close') }} on:mousedown={outside} />

<div class="menu" bind:this={el} style="left: {left}px; top: {top}px; width: {WIDTH}px" role="dialog" aria-label="Kill {task}">
  <div class="key mono">{task}</div>
  <button class="item kill" disabled={busy !== null} on:click={() => kill(true)}>
    <span class="what">{busy === true ? 'Killing…' : 'Kill and restart'}</span>
    <span class="why">same params, as a supervisor would</span>
  </button>
  <button class="item kill down" disabled={busy !== null} on:click={() => kill(false)}>
    <span class="what">{busy === false ? 'Killing…' : 'Kill, stays down'}</span>
    <span class="why">its dependents stop as on any stop</span>
  </button>
  <div class="note">shutdown() is skipped: its orders keep resting; leases and claims run out on their own.</div>
  {#if error}<div class="ferr">{error}</div>{/if}
</div>

<style>
  .menu {
    position: fixed; z-index: 300;
    background: var(--surface); border: 1px solid var(--border-strong); border-radius: var(--r);
    box-shadow: var(--shadow); padding: var(--s2);
    display: flex; flex-direction: column; gap: 2px;
  }
  .key { font-size: var(--fs-sm); font-weight: 600; padding: 2px var(--s2) var(--s1); overflow-wrap: anywhere; }
  .item {
    display: flex; flex-direction: column; align-items: flex-start; gap: 1px;
    padding: 6px var(--s2); border: none; border-radius: var(--r-sm);
    background: transparent; color: var(--text); cursor: pointer; text-align: left;
  }
  .item:hover:not(:disabled), .item:focus-visible { background: var(--surface-2); }
  .item:disabled { opacity: .5; cursor: wait; }
  .what { font-size: var(--fs-md); font-weight: 600; color: var(--orange); }
  .down .what { color: var(--red); }
  .why { font-size: var(--fs-label); color: var(--text-3); }
  .note { font-size: var(--fs-label); color: var(--text-3); padding: var(--s1) var(--s2) 0; border-top: 1px solid var(--border); margin-top: 2px; }
  .ferr { padding: 0 var(--s2); }
</style>
