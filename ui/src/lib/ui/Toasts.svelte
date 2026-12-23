<!-- Where toasts show: bottom centre of the content, above the tab bar on a phone. Mounted once, by the shell.
     A toast stays while the mouse is on it, while it has the focus and while its undo runs, so nobody loses the Undo
     on the way to it. An undo that fails says so in the toast's place. A toast that goes while it has the focus gives
     it back to what had it before, or to the page: the keyboard is never left on nothing. -->
<script lang="ts">
  import { describeError } from '$lib/api'
  import Icon from './Icon.svelte'
  import { popIn, popOut, settle } from './motion'
  import { dismiss, hold, release, toast, toasts } from './toast'
  import type { Toast } from './toast'

  let undoing: number | null = null
  let hovered: number | null = null
  let focused: number | null = null
  /** What had the focus before a toast took it */
  let origin: HTMLElement | null = null

  function enter(t: Toast, e: FocusEvent) {
    if (focused === null && e.relatedTarget instanceof HTMLElement && !e.relatedTarget.closest('.toasts')) origin = e.relatedTarget
    focused = t.id
  }

  function exit(t: Toast, e: FocusEvent & { currentTarget: HTMLElement }) {
    if (focused === t.id && !(e.relatedTarget instanceof Node && e.currentTarget.contains(e.relatedTarget))) focused = null
  }

  // The toast that has the focus went (its undo ran, it was dismissed, or what it was about moved on): the focus goes
  // back at once, not to nothing when its last frame leaves.
  $: if (focused !== null && !$toasts.some(t => t.id === focused)) {
    focused = null
    ;(origin?.isConnected ? origin : document.getElementById('content'))?.focus({ preventScroll: true })
  }

  $: for (const t of $toasts) {
    if (t.id === undoing || t.id === hovered || t.id === focused) hold(t.id)
    else release(t.id)
  }

  async function undo(t: Toast) {
    undoing = t.id
    try {
      await t.undo?.()
    } catch (e) {
      toast(`Could not undo: ${describeError(e)}`, { tone: 'bad' })
    }
    undoing = null
    dismiss(t.id)
  }
</script>

<div class="toasts" role="status" aria-live="polite">
  {#each $toasts as t (t.id)}
    <!-- svelte-ignore a11y-no-static-element-interactions -->
    <div
      class="toast {t.tone}" animate:settle in:popIn={{ y: 8 }} out:popOut={{ y: 8 }}
      on:pointerenter={e => { if (e.pointerType === 'mouse') hovered = t.id }} on:pointerleave={() => { if (hovered === t.id) hovered = null }}
      on:focusin={e => enter(t, e)} on:focusout={e => exit(t, e)}
    >
      <span class="t-icon"><Icon name={t.tone === 'bad' ? 'warning' : 'check-circle'} size={16} /></span>
      <span class="msg">{t.message}</span>
      {#if t.undo}<button type="button" class="btn small undo" aria-busy={undoing === t.id} on:click={() => undo(t)}>Undo</button>{/if}
      <button type="button" class="iconbtn" aria-label="Dismiss" on:click={() => dismiss(t.id)}><Icon name="x" size={14} /></button>
    </div>
  {/each}
</div>

<style>
  .toasts {
    position: fixed; z-index: var(--z-toast); bottom: 24px; left: 0; right: 0;
    display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 0 24px; pointer-events: none;
  }
  .toast {
    pointer-events: auto; display: flex; align-items: center; gap: 10px; max-width: 640px; padding: 8px 8px 8px 14px;
    background: var(--surface); border: 1px solid var(--border-2); border-left: 2px solid var(--green); border-radius: var(--radius);
    box-shadow: 0 8px 28px var(--shadow-color); font-size: 13px; color: var(--text);
  }
  .toast.bad { border-left-color: var(--red); }
  .t-icon { color: var(--green-text); flex: none; }
  .bad .t-icon { color: var(--red-text); }
  .msg { min-width: 0; overflow-wrap: anywhere; }
  .undo { height: 32px; font-size: 12.5px; font-weight: 600; flex: none; }
  @media (max-width: 768px) {
    .toasts { left: 0; padding: 0 12px; bottom: calc(var(--tabbar-height) + env(safe-area-inset-bottom) + 12px); align-items: stretch; }
    .toast { max-width: none; }
    .undo { height: 40px; }
  }
</style>
