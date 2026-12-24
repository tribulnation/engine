<!--
  One value of the form, as text. Empty, it shows in grey what it stands for (its default, `required`, `none`). What
  is typed counts as soon as it reads as a value (`set`); text that is none is said to be wrong once the cell is left
  (`raw`). A field with choices (an enum, true or false, a variant, or a market, account or asset from the catalogue)
  lists them under the cell: a click or Alt+Down opens all, typing narrows them, Enter picks. The list always answers
  the text as it reads now: Enter on a text whose choices are still on their way waits for them, and an id typed in
  full is taken as it is; one the engine's list does not have is said so there, once, and taken all the same. A
  changed cell shows what it was, struck, beside it: a click on that puts it back (`back`); Tab passes it by.
  However a cell is arrived at, its text is selected, so typing replaces it; a default nobody touched is replaced
  wherever the caret is. Text wraps and the cell grows; nothing is cut.
-->
<script lang="ts">
  import { createEventDispatcher, onDestroy, tick } from 'svelte'
  import CatalogueIcon from '$lib/components/CatalogueIcon.svelte'
  import type { FormField } from '$lib/types'
  import { choices, choiceType } from './choices'
  import { pressing } from './press'
  import { cellKind, matching, parseText, showValue } from './text'
  import type { Option } from './text'

  export let field: FormField
  export let value: unknown = undefined
  /** Text the cell was left with that is no value */
  export let raw: string | undefined = undefined
  export let placeholder = ''
  /** What a screen reader calls the cell: its param, and its item in a list */
  export let label: string
  /** The choices the schema gives; a market, account or asset looks its own up */
  export let options: Option[] | null = null
  /** The asset the form is about: its markets come first */
  export let asset: string | null = null
  /** What the value was, when it changed */
  export let was: string | null = null
  export let error: string | undefined = undefined
  export let disabled = false
  /** The cell's key, for the form to find it */
  export let k: string

  const dispatch = createEventDispatcher<{ set: unknown, raw: string, back: null, step: null, enter: null, move: { dr: number, dc: number } }>()
  const NOT_LISTED = "not in the engine's list"
  /** Choices listed at once; typing narrows them to the rest */
  const LIMIT = 60
  const popId = `pop-${Math.random().toString(36).slice(2)}`

  let el: HTMLTextAreaElement
  let cell: HTMLDivElement
  let pop: HTMLDivElement | undefined
  let text = ''
  /** The text was typed in since the cell was entered, and not yet read for good */
  let typed = false
  let atFocus = ''
  /** Just arrived at, by the keyboard or a press: the first click selects the text again, the next one puts the caret */
  let arrived = false
  let open: Option[] | null = null
  /** What is typed is not in the engine's list: said in place of the list, and nothing more */
  let none = false
  /** The cell was left holding such a value: marked, without a word */
  let odd = false
  let active = 0
  let asked = 0
  let wait: ReturnType<typeof setTimeout> | undefined
  /** Every choice of a catalogue field whose list does not depend on what is typed, once read, and the asset it was read for */
  let all: { list: Option[], asset: string | null } | null = null
  /** The list in sight answers the text as it reads now; false while its answer is on the way */
  let settled = true

  $: kind = cellKind(field)
  $: pick = !!options || !!choiceType(field)
  /** Any text is a value here, one that starts with "/" too: the key is never taken for the form's find */
  $: free = !pick && (kind === 'json' || (kind === 'text' && field.type === 'string'))
  /** What is wrong, in words. Not while a press is under way: the line would move what is pressed from under it. */
  let said: string | undefined = undefined
  $: if (!$pressing || !error) said = error && error !== 'required' ? error : undefined
  $: shown = raw ?? showValue(field, value)
  $: if (!typed) text = shown
  /** It holds its default: grey, as the default of an empty cell is, and replaced like one by what is typed */
  $: quiet = !typed && raw === undefined && value !== undefined && field.default !== undefined && field.default !== null
    && showValue(field, value) === showValue(field, field.default)

  /** Entered, a cell has its text selected: what is typed replaces it, as in a table. */
  function onFocus() {
    atFocus = text
    arrived = true
    el.select()
    dispatch('enter', null)
    // Once the bar has this cell's help line, which makes it taller.
    void tick().then(clearBar)
  }

  /** A default nobody touched reads as a placeholder: the first key replaces all of it, wherever a click left the caret. */
  function onBeforeInput() {
    if (again) reselect()
    if (quiet && (el.selectionStart !== 0 || el.selectionEnd !== el.value.length)) el.select()
  }

  /**
   * A cell that takes the focus under the form's bar, which stays at the bottom of the window, is brought above it,
   * with the line that says what it is (a phone has it under the row). Only a bar that sticks can cover a cell: in
   * its own place it comes after every table.
   */
  function clearBar() {
    const bar = document.querySelector('[data-form-bar]')?.getBoundingClientRect()
    if (!bar || bar.height === 0 || !cell || typeof window.scrollBy !== 'function') return
    const hint = cell.parentElement?.nextElementSibling
    const last = hint instanceof HTMLElement && hint.dataset.hint !== undefined && hint.offsetHeight ? hint : cell
    const under = last.getBoundingClientRect().bottom + 8 - bar.top
    if (under > 0) window.scrollBy({ top: under })
  }

  function touch() {
    if (typed) return
    typed = true
    dispatch('step', null)
  }

  function onInput() {
    text = el.value
    odd = false
    touch()
    const r = parseText(field, text)
    if (r.ok) dispatch('set', r.value)
    if (pick) suggest(false)
  }

  /** Read the text for good: its value, or the text itself when it is none. */
  function commit() {
    if (!typed) return
    typed = false
    const r = parseText(field, text)
    if (r.ok) dispatch('set', r.value)
    else dispatch('raw', text)
    if (r.ok) void mark()
  }

  /** In a list typed with commas, the entry being typed: the last one. */
  $: last = kind === 'ids' ? /[^\s,]*$/ : kind === 'specs' ? /[^,]*$/ : null

  /** The word being typed: all of the text, or the last entry of a list. */
  function word(): string {
    return last ? (last.exec(text)?.[0] ?? '').trimStart() : text
  }

  /** The choices at hand without asking anyone: the schema's own, or the catalogue's list once read. */
  function atHand(): Option[] | null {
    return options ?? (all && all.asset === asset ? all.list : null)
  }

  /**
   * The choices that answer `q`, from the catalogue: its whole list (read once, then narrowed here), or a search for
   * an asset. Null when the catalogue cannot be read: the id is typed as before, and nothing is said about it.
   */
  async function lookup(q: string): Promise<Option[] | null> {
    try {
      if (choiceType(field) === 'asset') return await choices(field, q, asset)
      const of = asset
      const list = await choices(field, '', of)
      all = { list, asset: of }
      return matching(list, q)
    } catch {
      return null
    }
  }

  /** Whether `q` names something the engine's list, which was read, does not have. A market typed with a multiplier of one's own is still that market. */
  function unknown(q: string, found: Option[]): boolean {
    if (found.length || options || !q.trim()) return false
    const list = atHand()
    return !list || !matching(list, q.trim().split(/\s+/)[0]).length
  }

  /**
   * `known`: `found` is the engine's whole answer to `q`, so having none means the list has none. A list of every
   * choice (`every`) opens on the one the cell holds, and on none when it holds another: Enter then leaves the value be.
   */
  function show(found: Option[], q: string, known = true, every = false) {
    const held = every ? word().trim() : q.trim()
    const at = found.findIndex(o => o.value === held)
    // The one it holds is in sight, however far down the engine's list it is.
    open = found.length ? (at >= LIMIT ? [found[at], ...found.slice(0, LIMIT - 1)] : found.slice(0, LIMIT)) : null
    none = known && unknown(q, found)
    active = at >= LIMIT ? 0 : at >= 0 || every ? at : 0
    void tick().then(() => {
      place()
      pop?.children[active]?.scrollIntoView?.({ block: 'nearest' })
    })
  }

  /**
   * List the choices for what is typed (`every`: for anything). Those at hand show at once. A catalogue's are asked
   * for: until they are in, what was in sight is narrowed to the text, so no row answers an older one.
   */
  function suggest(every: boolean) {
    clearTimeout(wait)
    const mine = ++asked
    const q = every ? '' : word()
    const source = atHand()
    if (source) {
      settled = true
      return show(matching(source, q), q, true, every)
    }
    settled = false
    if (open) show(matching(open, q), q, false, every)
    wait = setTimeout(async () => {
      const found = await lookup(q)
      if (mine !== asked || document.activeElement !== el) return
      settled = true
      show(found ?? [], q, found !== null, every)
    }, open ? 120 : 0)
  }

  function close() {
    asked++
    clearTimeout(wait)
    open = null
    none = false
    settled = true
  }

  /**
   * Mark a value the engine's list does not have, once it is read for good: it is taken all the same. A market typed
   * with a multiplier of one's own is still that market.
   */
  async function mark() {
    const q = word().trim()
    if (!pick || options || !q) return
    const found = await lookup(q)
    if (found === null || typed || word().trim() !== q) return
    const id = (o: string) => o.split(/\s+/)[0].toLowerCase()
    odd = !(choiceType(field) === 'asset' ? found : all?.list ?? found).some(o => id(o.value) === id(q))
  }

  /**
   * Enter: pick the row in sight, or read the text when there is none. A list still on its way is waited for, so the
   * row picked always answers the whole text; typing on, or leaving, meanwhile drops this Enter.
   */
  async function enter() {
    if (pick && typed && !settled) {
      clearTimeout(wait)
      const mine = ++asked
      const q = word()
      const found = await lookup(q)
      if (mine !== asked || document.activeElement !== el) return
      settled = true
      show(found ?? [], q, found !== null)
    }
    if (open && open[active]) choose(open[active])
    else commit()
    dispatch('move', { dr: 1, dc: 0 })
  }

  function choose(o: Option) {
    touch()
    odd = false
    text = last ? text.replace(last, m => m.slice(0, m.length - m.trimStart().length) + o.value) : o.value
    close()
    commit()
    // Picked, not typed: what is typed next replaces it.
    void tick().then(() => { if (document.activeElement === el && !last) el.select() })
  }

  function onKey(e: KeyboardEvent) {
    arrived = false
    const len = el.value.length
    const [a, b] = [el.selectionStart, el.selectionEnd]
    const all = a === 0 && b === len
    const oneLine = !el.value.includes('\n') && el.offsetHeight <= parseFloat(getComputedStyle(el).minHeight || '0') + 4
    if (e.key === 'Enter' && !e.ctrlKey && !e.metaKey) {
      // Never a line break: a value is one line. Shift goes up a row, as in a table.
      e.preventDefault()
      if (!e.shiftKey && !e.altKey) return void enter()
      close()
      commit()
      if (e.shiftKey) dispatch('move', { dr: -1, dc: 0 })
    } else if (e.key === 'Escape') {
      if (open || none) {
        e.stopPropagation()
        close()
      } else if (typed) {
        // As it was when the cell was entered, and selected again: what is typed next replaces it.
        e.stopPropagation()
        text = atFocus
        commit()
        void tick().then(() => { if (document.activeElement === el) el.select() })
      }
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      const d = e.key === 'ArrowDown' ? 1 : -1
      if (open) {
        e.preventDefault()
        active = active < 0 ? (d > 0 ? 0 : open.length - 1) : (active + d + open.length) % open.length
        void tick().then(() => pop?.children[active]?.scrollIntoView?.({ block: 'nearest' }))
      } else if (e.altKey && pick) {
        e.preventDefault()
        suggest(true)
      } else if (oneLine || all || (d < 0 ? b === 0 : a === len)) {
        e.preventDefault()
        commit()
        dispatch('move', { dr: d, dc: 0 })
      }
    } else if (!open && !e.shiftKey && ((e.key === 'ArrowLeft' && (all || b === 0)) || (e.key === 'ArrowRight' && (all || a === len)))) {
      // At an end of the text, or with all of it selected, left and right go to the next column; with none there, the caret moves as in any text.
      if (!dispatch('move', { dr: 0, dc: e.key === 'ArrowLeft' ? -1 : 1 }, { cancelable: true })) e.preventDefault()
    }
  }

  /**
   * The first click on a cell just arrived at leaves its text selected, whether the press brought the focus or the
   * keyboard had: what is typed next replaces it. A press that dragged a selection of its own keeps that.
   */
  function onClick() {
    const first = arrived
    arrived = false
    if (first && !typed) {
      if (el.selectionStart === el.selectionEnd) el.select()
      // A press on text that is all selected (the keyboard brought the focus) drops the selection only after its click: taken again then.
      else if (el.selectionStart === 0 && el.selectionEnd === el.value.length) {
        again = true
        setTimeout(reselect)
      }
    }
    if (pick && !open && !typed) suggest(true)
  }

  /** The selection is to be taken again once the browser is done with a click */
  let again = false
  function reselect() {
    if (again && document.activeElement === el && !typed) el.select()
    again = false
  }

  /** A press beside the text (on the arrow of a list, say) is a press on the cell. */
  function onEdge(e: MouseEvent) {
    if (e.target !== cell || disabled) return
    e.preventDefault()
    el.focus()
    arrived = false
    if (!pick || typed) return
    if (open) close()
    else suggest(true)
  }

  /** Put the old value back, and stay on the cell. */
  function back() {
    dispatch('back', null)
    el.focus()
  }

  /**
   * Under the cell, down to the bar at the foot of the form; where the bar leaves too little room (a short form has
   * it right under its last row), under the cell and across the bar; over the cell only when the window ends there.
   */
  function place() {
    if (!pop || !cell) return
    const r = cell.getBoundingClientRect()
    const tabs = document.querySelector('[data-tabbar]')?.getBoundingClientRect()
    const floor = Math.min(window.visualViewport?.height ?? window.innerHeight, tabs && tabs.height ? tabs.top : Infinity)
    const bar = document.querySelector('[data-form-bar]')?.getBoundingClientRect()
    // A list wants room for a few rows; the one line that says there is none goes anywhere.
    const need = open ? 150 : 40
    const toBar = Math.min(floor, bar && bar.height ? bar.top : Infinity) - r.bottom - 8
    const below = toBar >= need ? toBar : floor - r.bottom - 8
    const above = r.top - 8
    const up = below < need && above > below
    pop.style.minWidth = `${Math.min(open ? Math.max(r.width, 300) : r.width, window.innerWidth - 16)}px`
    pop.style.maxHeight = `${Math.max(88, Math.min(272, up ? above : below))}px`
    pop.style.maxWidth = `${window.innerWidth - 16}px`
    // Measured where it will be: at the window's edge a list is narrower than in the open.
    pop.style.left = '8px'
    pop.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - pop.getBoundingClientRect().width - 8))}px`
    pop.style.top = `${up ? r.top - pop.offsetHeight - 2 : r.bottom + 2}px`
  }

  let listening = false
  $: listen(!!open || none)
  function listen(on: boolean) {
    if (typeof window === 'undefined' || on === listening) return
    listening = on
    const f = on ? window.addEventListener : window.removeEventListener
    f('scroll', place, true)
    f('resize', place)
  }
  onDestroy(() => {
    listen(false)
    clearTimeout(wait)
  })

  /** As tall as its text, or as what stands in for it while empty. */
  function fit(node: HTMLTextAreaElement, _text: string) {
    const size = () => {
      const empty = !node.value
      if (empty) node.value = node.placeholder
      node.style.height = 'auto'
      node.style.height = `${node.scrollHeight}px`
      if (empty) node.value = ''
    }
    size()
    const seen = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(size)
    seen?.observe(node)
    return { update: size, destroy: () => seen?.disconnect() }
  }
</script>

<!-- svelte-ignore a11y-no-static-element-interactions -->
<div
  class="cell" class:quiet class:pick class:odd class:changed={was !== null} class:err={!!error} class:miss={error === 'required'} class:gone={disabled}
  bind:this={cell} data-k={k} title={odd ? NOT_LISTED : undefined} on:mousedown={onEdge}
>
  <textarea
    bind:this={el} rows="1" value={text} {placeholder} {disabled} aria-label={label} aria-invalid={error ? 'true' : undefined}
    autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" enterkeyhint="next"
    inputmode={options ? 'none' : kind === 'number' ? 'decimal' : undefined}
    role={pick ? 'combobox' : undefined} aria-expanded={pick ? !!open : undefined} aria-controls={open ? popId : undefined}
    aria-activedescendant={open && active >= 0 ? `${popId}-${active}` : undefined} aria-autocomplete={pick ? 'list' : undefined}
    data-typed={typed ? '' : undefined} data-slash={!typed && !free ? '' : undefined}
    use:fit={`${text}\n${placeholder}`}
    on:beforeinput={onBeforeInput} on:input={onInput} on:keydown={onKey} on:click={onClick}
    on:focus={onFocus}
    on:blur={() => { close(); commit() }}
  ></textarea>
  {#if pick && !disabled}<svg class="chev" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M2 3.5l3 3 3-3" /></svg>{/if}
  {#if was !== null && !disabled}
    <!-- Out of the Tab order: Tab goes from value to value, and Ctrl+Z puts a change back from the keyboard. -->
    <button type="button" class="was" tabindex="-1" title="Put back {was}" aria-label="{label} was {was}: put it back" on:mousedown|preventDefault on:click={back}>{was}</button>
  {/if}
  {#if said}<div class="msg" role="alert">{said}</div>{/if}
  {#if open}
    <!-- The list never takes the focus: the cell keeps it, and the arrow keys and Enter work from there. -->
    <!-- svelte-ignore a11y-no-static-element-interactions -->
    <div class="pop" role="listbox" tabindex="-1" id={popId} bind:this={pop} on:mousedown|preventDefault>
      {#each open as o, i (i)}
        <!-- svelte-ignore a11y-click-events-have-key-events a11y-interactive-supports-focus -->
        <div class="opt" class:on={i === active} role="option" id="{popId}-{i}" aria-selected={i === active} on:click={() => choose(o)}>
          {#if o.icons}<span class="icons">{#each o.icons as icon}<CatalogueIcon src={icon.src} label={icon.label} />{/each}</span>{/if}
          <span class="ov">{o.value}</span>
          {#if o.note}<small>{o.note}</small>{/if}
        </div>
      {/each}
    </div>
  {:else if none}
    <div class="pop none" role="status" id={popId} bind:this={pop}>{NOT_LISTED}</div>
  {/if}
</div>

<style>
  .cell { position: relative; display: flex; flex-wrap: wrap; align-items: flex-start; min-width: 0; min-height: var(--f-row); background: var(--surface); box-shadow: inset 0 0 0 1px var(--border-soft); }
  .cell:hover, .cell:focus-within { background: var(--surface-2); }
  /* The cell one is on has a bright, neutral outline. Changed is blue, as a new column is; red is kept for what is wrong. */
  .cell:focus-within { box-shadow: inset 0 0 0 1px var(--text); }
  .cell.changed { background: var(--blue-soft); }
  .cell.err:not(:focus-within) { box-shadow: inset 0 0 0 1px var(--red); }
  .cell.gone { opacity: 0.45; }
  .cell.gone textarea { text-decoration: line-through; }
  textarea {
    flex: 1 1 12ch; min-width: 0; min-height: var(--f-row); margin: 0; padding: calc((var(--f-row) - 18px) / 2) 10px; display: block;
    border: 0; border-radius: 0; background: none; outline: 0; resize: none; overflow: hidden;
    color: var(--text); font: 500 13px/18px var(--font-data); overflow-wrap: anywhere;
  }
  textarea::placeholder { color: var(--muted-2); font-weight: 400; opacity: 1; }
  /* Not in the engine's list: marked as a word a dictionary does not have. */
  .cell.odd textarea { text-decoration: underline wavy var(--yellow); text-underline-offset: 3px; }
  .cell.quiet:not(:focus-within) textarea { color: var(--muted); font-weight: 400; }
  .cell.miss textarea::placeholder { color: var(--red-text); }
  /* A cell that lists choices says so at rest. */
  .chev { flex: none; align-self: flex-start; margin: calc((var(--f-row) - 10px) / 2) 8px 0 -4px; fill: none; stroke: var(--muted-2); stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; pointer-events: none; }
  /* What it was: beside the text while it fits there whole, else on a line of its own. */
  .was {
    flex: 0 0 auto; max-width: 100%; min-height: var(--f-row); padding: 0 10px; border: 0; border-radius: 0; background: none; cursor: pointer;
    color: var(--muted); font: 400 13px/18px var(--font-data); text-decoration: line-through; text-align: left; overflow-wrap: anywhere;
    transition: background-color var(--t-fast);
  }
  .was:hover { background: var(--surface-2); color: var(--text); }
  .was:focus-visible { outline: 2px solid var(--focus-ring, var(--accent)); outline-offset: -2px; }
  /* Under the text, so the row's name stays in line with its value. */
  .msg { flex: 1 0 100%; padding: 0 10px 6px; font-size: 12px; line-height: 16px; color: var(--red-text); overflow-wrap: anywhere; }

  .pop {
    position: fixed; z-index: var(--z-menu); overflow-y: auto; overscroll-behavior: contain;
    background: var(--surface-2); border: 1px solid var(--border-2); border-radius: var(--radius); box-shadow: var(--shadow-pop);
  }
  /* It only says something: a press on it is a press on what it lies over. */
  .pop.none { padding: 7px 10px; font: 12.5px/18px var(--font-body); color: var(--muted); pointer-events: none; }
  .opt { display: flex; flex-wrap: wrap; align-items: center; gap: 0 10px; min-height: 32px; padding: 4px 10px; font: 13px/18px var(--font-data); color: var(--text); cursor: pointer; }
  .opt small { flex: 1 1 96px; font: 12px/16px var(--font-body); color: var(--muted); text-align: right; }
  .opt.on, .opt:hover { background: var(--accent-soft); }
  .ov { max-width: 100%; overflow-wrap: anywhere; }
  .icons { display: inline-flex; flex: none; }
  .icons :global(.ci + .ci) { margin-left: -5px; }

  @media (max-width: 768px) {
    textarea, .was { font-size: 16px; line-height: 22px; }
    .was { min-width: 40px; text-align: center; }
    textarea { padding: calc((var(--f-row) - 22px) / 2) 10px; }
    .opt { min-height: 44px; }
  }
</style>
