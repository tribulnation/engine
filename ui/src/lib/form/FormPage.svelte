<!--
  The page around a form's tables: its title (a verb and a name, typed in where it is new), "find" for a long form, and
  a bar that stays at the foot of the window. The bar says what the param one is on does, then: "N changes" (shows
  only what changed), "json" (exactly what is sent, with what differs from what is there marked), the way out, and
  the one button that sends. There is no review page: the proof of a change is in its cell.
  Keys: Ctrl+Enter sends, Ctrl+Z takes the last change back, "/" goes to find, Enter in find goes to the first field
  it found. On a phone the line about a param is under its row instead (ParamForm), so the bar is only its buttons.
  Leaving with changes asks first, in the bar; the caller leaves through `leave` once they are sent. Nothing is sent
  while the page has lost the engine.
-->
<script lang="ts">
  import { createEventDispatcher, onMount, setContext, tick } from 'svelte'
  import { afterNavigate, beforeNavigate, goto } from '$app/navigation'
  import { offline } from '$lib/live'
  import { toast } from '$lib/ui/toast'
  import { codeSpans } from '$lib/utils'
  import type { Help } from './model'
  import { pressing } from './press'

  /** What the page does to the name in its title: `start`, `edit`, `new` */
  export let verb: string
  /** What differs from what is there; null where nothing is compared (a new task or stack) */
  export let changes: number | null = null
  /** Show only the rows that changed */
  export let only = false
  /** Offer "find": the form is long */
  export let find = false
  export let query = ''
  /** `query` finds nothing */
  export let miss = false
  /** Exactly what is sent */
  export let json: unknown = undefined
  /** What is there now, to mark what differs */
  export let jsonWas: unknown = undefined
  /** The param one is on */
  export let help: Help | null = null
  /** Cells that stop the form from being sent */
  export let fix = 0
  /** What went wrong with the whole form */
  export let error = ''
  /** What is wrong with the name in the title: said under it */
  export let titleError = ''
  /** Nothing can be sent before something is put right: the button says how much, and goes there */
  export let fixing = false
  /** The button that sends, by what it does */
  export let primary: string
  export let busy = false
  /** Nothing to send yet: the button looks off, and still says why when pressed */
  export let idle = false
  /** Where the way out leads */
  export let back: string
  /** Something would be lost by leaving */
  export let dirty = false
  /** The bar holds a plan: on a phone it then goes with the page, so it does not cover the form */
  export let tall = false
  /** A few words before the buttons */
  export let note = ''
  /** The changes were just discarded: the bar offers them back until the form is edited again */
  export let discarded = false

  const dispatch = createEventDispatcher<{ submit: null, discard: null, undo: null, step: null, restore: null }>()
  setContext('form', { step: () => dispatch('step', null) })

  let root: HTMLElement
  let bar: HTMLElement
  let findInput: HTMLInputElement
  let showJson = false
  /** Where the reader was going when asked whether to lose the changes */
  let going: string | null = null
  let free = false
  /** The field one was on last: where "Keep editing" goes back to */
  let lastField: HTMLElement | null = null

  /**
   * A form opens on its first field: the name of a new one, else its first value. Not on a touch screen, where that
   * raises the keyboard. The router moves the focus to the top of a page it went to, once it is drawn: taken again
   * after that.
   */
  function enter(): boolean {
    if (!root || document.activeElement !== document.body) return true
    if (typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches) return true
    const first = root.querySelector<HTMLElement>('h1 input') ?? root.querySelector<HTMLElement>('[data-k] textarea:not(:disabled)')
    first?.focus()
    return !!first
  }
  onMount(() => {
    // A form whose fields come from the engine has none yet when it opens: its first one is waited for, a moment.
    let watch: MutationObserver | null = null
    const done = () => { watch?.disconnect(); watch = null }
    void tick().then(() => {
      if (enter() || typeof MutationObserver !== 'function') return
      watch = new MutationObserver(() => { if (enter()) done() })
      watch.observe(root, { childList: true, subtree: true })
      setTimeout(done, 5000)
    })
    return done
  })
  afterNavigate(() => { enter() })

  function keep() {
    going = null
    void tick().then(() => (lastField?.isConnected ? lastField : root.querySelector<HTMLElement>('[data-k] textarea:not(:disabled)'))?.focus())
  }

  const FOCUSABLE = 'textarea:not(:disabled), input, button, a[href]'

  /**
   * Do something that may take what has the focus off the page (a button that goes with the changes, a column an undo
   * takes back): the focus then stays as near as it can, on the first thing to focus in what is left around it, or on
   * `next` in the bar when that is there. A cell that stays has its new text selected, as one arrived at.
   */
  async function staying(act: () => void, next = '') {
    const around: Element[] = []
    for (let n = document.activeElement; n && n !== root && root.contains(n); n = n.parentElement) around.push(n)
    act()
    await tick()
    const to = next ? bar.querySelector<HTMLElement>(next) : null
    if (to) return to.focus()
    if (!around.length) return
    if (around[0].isConnected) return void (around[0] instanceof HTMLTextAreaElement && around[0].select())
    const home = around.find(n => n.isConnected)
    ;(home?.querySelector<HTMLElement>(FOCUSABLE) ?? bar.querySelector<HTMLElement>('.go .btn'))?.focus()
  }

  /** The focus goes where the bar asks whether to leave, so the answer is one key away. */
  $: if (going !== null) void tick().then(() => bar?.querySelector<HTMLElement>('.acts .btn')?.focus())

  /**
   * A button or a link that took the focus under the bar, which stays at the foot of the window, is brought above it
   * (a cell does this itself, with the line about it).
   */
  function clearBar(el: HTMLElement) {
    const foot = bar.getBoundingClientRect()
    if (el instanceof HTMLTextAreaElement || bar.contains(el) || !foot.height || typeof window.scrollBy !== 'function') return
    const under = el.getBoundingClientRect().bottom + 8 - foot.top
    if (under > 0) window.scrollBy({ top: under })
  }

  beforeNavigate(nav => {
    if (!dirty || free || nav.willUnload) {
      // A reload or a closed tab asks the browser's own question.
      if (dirty && !free && nav.willUnload) nav.cancel()
      return
    }
    nav.cancel()
    going = nav.to ? nav.to.url.pathname + nav.to.url.search : back
  })

  /** Go on without asking: the changes are sent, or given up. Once sent, Back skips the form: it has nothing left to send. */
  export function leave(href: string, sent = false) {
    free = true
    return (sent ? goto(href, { replaceState: true }) : goto(href))
  }

  /** From the name in the title, or from find, on to the first cell, as Enter does from a cell to the next. */
  function intoTable(e: KeyboardEvent) {
    const down = e.key === 'ArrowDown' && e.target === findInput
    if ((e.key !== 'Enter' && !down) || e.ctrlKey || e.metaKey || !(e.target instanceof HTMLInputElement)) return
    e.preventDefault()
    // What find found, not the row that only names its column.
    const first = (e.target === findInput ? root.querySelector<HTMLElement>('[data-hit] [data-k] textarea:not(:disabled)') : null)
      ?? root.querySelector<HTMLElement>('[data-k] textarea:not(:disabled)')
    first?.focus()
  }

  /** Put the focus on the first cell that stops the form, with the whole form in sight. */
  export async function toFirstError() {
    showJson = false
    only = false
    query = ''
    await tick()
    const el = root?.querySelector<HTMLElement>('[aria-invalid="true"]')
    el?.focus()
    el?.scrollIntoView?.({ block: 'center' })
  }

  /** Bring the foot of the bar in sight: what it now holds is to be read. */
  export async function toBar() {
    await tick()
    bar?.scrollIntoView?.({ block: 'end' })
  }

  function submit() {
    if ($offline) return
    if (fixing && fix) return void toFirstError()
    // A cell still typed in is read first; the focus stays where it was, for when the engine says no.
    const a = document.activeElement
    if (a instanceof HTMLElement && a.dataset.typed !== undefined) {
      a.blur()
      a.focus({ preventScroll: true })
    }
    dispatch('submit', null)
  }

  function onKey(e: KeyboardEvent) {
    const a = document.activeElement
    const mod = e.ctrlKey || e.metaKey
    const typing = a instanceof HTMLInputElement || a instanceof HTMLTextAreaElement
    if (e.key === 'Enter' && mod) {
      e.preventDefault()
      submit()
    } else if (e.key === '/' && find && !mod && !e.altKey && (!typing || yields(a))) {
      e.preventDefault()
      findInput?.focus()
    } else if (mod && !e.shiftKey && e.key.toLowerCase() === 'z') {
      // Text still being typed is the browser's to take back; anything else is a step of the form.
      if (a instanceof HTMLElement && a.dataset.typed !== undefined) return
      if (a === findInput) return
      e.preventDefault()
      void staying(() => dispatch('undo', null))
    }
  }

  /**
   * Whether "/" in a field goes to find: in a name, which cannot have one, and in a cell just arrived at whose value
   * cannot start with one. Its text is selected then, so the key would replace the value.
   */
  function yields(a: HTMLInputElement | HTMLTextAreaElement): boolean {
    if (a === findInput) return false
    if (a instanceof HTMLInputElement) return !!a.closest('h1')
    return a.dataset.slash !== undefined && a.selectionStart === 0 && a.selectionEnd === a.value.length
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(json, null, 2))
      toast('Copied as JSON')
    } catch {
      toast('The browser did not let the page copy', { tone: 'bad' })
    }
  }

  type Line = { text: string, kind: 'same' | 'add' | 'del' }

  /** The lines of `b`, with those `a` had and `b` has not before the ones that took their place. */
  function diff(a: string[], b: string[]): Line[] {
    const n = a.length, m = b.length
    const lcs = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1))
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) {
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1])
    }
    const out: Line[] = []
    let i = 0, j = 0
    while (i < n || j < m) {
      if (i < n && j < m && a[i] === b[j]) { out.push({ text: b[j], kind: 'same' }); i++; j++ }
      else if (i < n && (j >= m || lcs[i + 1][j] >= lcs[i][j + 1])) out.push({ text: a[i++], kind: 'del' })
      else out.push({ text: b[j++], kind: 'add' })
    }
    return out
  }

  /** `v` with its keys in the order `like` has them, the rest after: a key typed again is not a line that moved. */
  function ordered(v: unknown, like: unknown): unknown {
    if (Array.isArray(v)) return v.map((x, i) => ordered(x, Array.isArray(like) ? like[i] : undefined))
    if (v === null || typeof v !== 'object') return v
    const o = v as Record<string, unknown>
    const was = like !== null && typeof like === 'object' && !Array.isArray(like) ? like as Record<string, unknown> : {}
    return Object.fromEntries([...Object.keys(was).filter(k => k in o), ...Object.keys(o).filter(k => !(k in was))].map(k => [k, ordered(o[k], was[k])]))
  }

  const text = (v: unknown) => JSON.stringify(v, null, 2).split('\n')
  $: lines = !showJson ? [] : jsonWas === undefined ? text(json).map((t): Line => ({ text: t, kind: 'same' })) : diff(text(jsonWas), text(ordered(json, jsonWas)))
  $: count = changes === null ? '' : `${changes} ${changes === 1 ? 'change' : 'changes'}`
  /** What the button reads. It changes only between presses: a cell left by a press on the bar must not move the buttons from under it. */
  let label = primary
  $: if (!$pressing) label = primary
  $: if (!changes) only = false
</script>

<svelte:window on:keydown={onKey} />

<!-- svelte-ignore a11y-no-static-element-interactions -->
<div class="fp" data-form-page bind:this={root} on:focusin={e => { if (e.target instanceof HTMLTextAreaElement || e.target instanceof HTMLInputElement) lastField = e.target; else if (e.target instanceof HTMLElement) clearBar(e.target) }}>
  <!-- svelte-ignore a11y-no-noninteractive-element-interactions a11y-no-static-element-interactions -->
  <header class="top" on:keydown={intoTable}>
    <h1><span class="verb">{verb}</span> <slot name="title" /></h1>
    {#if find}
      <label class="findbox" class:miss>
        <input
          bind:this={findInput} bind:value={query} class="find" type="text" placeholder="find" aria-label="Find a param by its name, its group or a value"
          autocomplete="off" autocapitalize="off" spellcheck="false"
          on:keydown={e => { if (e.key === 'Escape') query = '' }}
        />
        {#if miss}<span class="nomatch" role="status">no match</span>{:else}<kbd>/</kbd>{/if}
      </label>
    {/if}
  </header>
  {#if titleError}<p class="terr" role="alert">{titleError}</p>{/if}
  <slot name="lede" />

  {#if showJson}
    <pre class="json" aria-label="What is sent">{#each lines as l}<span class={l.kind}>{l.text}{'\n'}</span>{/each}</pre>
  {:else}
    <slot />
  {/if}

  <footer class="bar" class:tall data-form-bar bind:this={bar}>
    <div class="in">
      <div class="help" class:none={!help || showJson} aria-live="polite">
        {#if help && !showJson}
          <p>{#if help.item}<span class="item">{help.item}</span> {/if}<b>{help.name}</b> {#each codeSpans(help.about) as part}{#if part.code}<code>{part.text}</code>{:else}{part.text}{/if}{/each}{#if help.facts}<span class="facts">{help.about ? ' · ' : ''}{help.facts}</span>{/if}</p>
        {/if}
      </div>
      <slot name="plan" />
      {#if error}<p class="ferr" role="alert">{error}</p>{/if}
      {#if going !== null}
        <div class="acts" role="alert">
          <span class="ask">Leave and lose {changes ? count : 'what you typed'}?</span>
          <span class="grow"></span>
          <button type="button" class="btn" on:click={keep}>Keep editing</button>
          <button type="button" class="btn danger" on:click={() => going !== null && leave(going)}>Leave</button>
        </div>
      {:else}
        <div class="acts">
          {#if changes}
            <button type="button" class="tog" aria-pressed={only} title="Show only what changed" on:click={() => { only = !only; showJson = false }}>{count}</button>
          {:else if discarded}
            <button type="button" class="tog" data-restore title="Ctrl+Z" on:click={() => staying(() => dispatch('restore', null))}>undo discard</button>
          {/if}
          {#if json !== undefined}
            <button type="button" class="tog" aria-pressed={showJson} title="Exactly what is sent" on:click={() => { showJson = !showJson }}>json</button>
          {/if}
          {#if showJson}<button type="button" class="tog" on:click={copy}>copy</button>{/if}
          {#if fix && !fixing}<button type="button" class="tog bad" on:click={toFirstError}>{fix} to fix</button>{/if}
          <span class="grow"></span>
          {#if note}<span class="note">{note}</span>{/if}
          <!-- The two stay side by side: on a narrow screen they wrap together, under what is counted. -->
          <span class="go">
            {#if changes}
              <button type="button" class="btn" on:click={() => staying(() => dispatch('discard', null), '[data-restore]')}>Discard</button>
            {:else}
              <a class="btn" href={back}>Cancel</a>
            {/if}
            <button type="button" class="btn primary" class:fixing={fixing && fix > 0} title={$offline ? 'The engine is not answering' : 'Ctrl+Enter'} aria-busy={busy} aria-disabled={idle || $offline ? 'true' : undefined} on:click={submit}>{label}</button>
          </span>
        </div>
      {/if}
    </div>
  </footer>
</div>

<style>
  /* The title and the bar are as wide as a table of one column, on every form: a table of several goes on to the right of them. */
  .fp { --w: 600px; }
  /* Inside a form the focus is a neutral bright outline: red is what is wrong. */
  .fp :global(:focus-visible) { outline-color: var(--text); }
  .top, .in, .json { max-width: var(--w); }
  /* The same room under the title with a line about the form (the lede pulls itself up into it) and without one. */
  .top { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 24px; margin-bottom: 22px; }
  .terr { max-width: var(--w); margin: -14px 0 22px; font-size: 12.5px; line-height: 18px; color: var(--red-text); overflow-wrap: anywhere; }
  h1 { min-width: 0; font: 600 20px/32px var(--font-data); letter-spacing: -0.01em; overflow-wrap: anywhere; }
  h1::before { content: '›\00a0'; color: var(--accent-text); }
  .verb { color: var(--muted); font-weight: 400; }
  .findbox { margin-left: auto; display: flex; align-items: center; gap: 8px; width: 240px; height: 32px; padding: 0 8px 0 10px; background: var(--surface); border-radius: var(--radius); }
  .findbox:focus-within { box-shadow: inset 0 0 0 1px var(--text); }
  .find { flex: 1; min-width: 0; height: 100%; border: 0; background: none; outline: 0; color: var(--text); font: 13px var(--font-data); }
  .find::placeholder { color: var(--muted-2); opacity: 1; }
  .nomatch { font-size: 12px; color: var(--red-text); white-space: nowrap; }
  kbd { font: 11px var(--font-data); color: var(--muted-2); border: 1px solid var(--border-2); border-radius: 3px; padding: 0 5px; }

  .json { margin-top: 16px; font: 12px/18px var(--font-data); color: var(--text-soft); white-space: pre-wrap; overflow-wrap: anywhere; }
  .json .add { color: var(--text); font-weight: 600; box-shadow: -12px 0 0 var(--bg), -14px 0 0 var(--accent); }
  .json .del { color: var(--accent-text); text-decoration: line-through; }

  /* Its ground goes on to the window's edge, under a table that does. */
  .bar { position: sticky; bottom: 0; z-index: 5; margin-top: 16px; background: var(--bg); box-shadow: 50vw 0 0 var(--bg), -14px 0 0 var(--bg); }
  .in { display: flex; flex-direction: column; padding-bottom: 16px; border-top: 1px solid var(--border); }
  .help { min-height: 58px; padding: 10px 0; font-size: 12.5px; line-height: 19px; color: var(--muted); }
  .help p { max-width: 760px; overflow-wrap: anywhere; }
  .help b { font: 600 12.5px var(--font-data); color: var(--text); }
  .help code { font: 12px var(--font-data); color: var(--text-soft); }
  .item { font: 12.5px var(--font-data); color: var(--text-soft); }
  .facts { color: var(--muted-2); }
  .ferr { padding: 0 0 10px; font-size: 12.5px; line-height: 18px; color: var(--red-text); overflow-wrap: anywhere; }
  .acts { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  .grow { flex: 1; }
  .go { display: inline-flex; gap: 8px; margin-left: auto; }
  .ask, .note { font-size: 12.5px; color: var(--text-soft); }
  .note { color: var(--muted); }
  .tog {
    min-height: 32px; padding: 0 8px 0 0; margin-right: 8px; border: 0; background: none; cursor: pointer;
    font: 12.5px var(--font-data); color: var(--muted); white-space: nowrap;
  }
  .tog:hover:not(:disabled) { color: var(--text); }
  .tog:disabled { cursor: default; color: var(--muted-2); }
  .tog[aria-pressed='true'] { color: var(--accent-text); text-decoration: underline; text-underline-offset: 4px; }
  .tog.bad { color: var(--red-text); }
  .btn.primary[aria-disabled='true'] { background: none; border-color: var(--border); color: var(--muted-2); filter: none; cursor: default; }
  .btn.primary.fixing { background: none; border-color: var(--red); color: var(--red-text); filter: none; }

  @media (pointer: coarse) { kbd { display: none; } }
  @media (max-width: 768px) {
    h1 { font-size: 18px; }
    .findbox { width: 100%; height: 44px; }
    .find { font-size: 16px; }
    /* Over the tab bar, edge to edge. */
    .bar { bottom: calc(var(--tabbar-height) + env(safe-area-inset-bottom)); margin: 16px calc(-1 * var(--pad-x)) 0; padding: 0 var(--pad-x); }
    /* What a param is, is under its row here. */
    .help { display: none; }
    /* Brought in sight, its buttons clear the tab bar. */
    .bar.tall { position: static; scroll-margin-bottom: calc(var(--tabbar-height) + env(safe-area-inset-bottom) + 8px); }
    .in { padding: 10px 0 12px; }
    .tog { min-height: 40px; }
  }
  /* A phone on its side, or with its keyboard up: the bar goes with the page, so it cannot cover what is typed. */
  @media (max-height: 520px) { .bar { position: static; } }
</style>
