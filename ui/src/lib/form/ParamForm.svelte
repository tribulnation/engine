<!--
  The tables of a form (`sections`): one per object and per list of objects, a row per param, a column per item of a
  list, with duplicate, remove and "+" on it. A long table shows only what is set, the rest behind "+ N at default".
  `query` narrows the rows to those found, `only` to those that changed. Nothing is kept here but what is in sight:
  every edit goes up as a new `Doc` (`change`), after `step` (the form's undo) for one made in one go.
  A table of several columns keeps its head in sight while the page scrolls through it (each column's number and
  first value), and fades at the side where columns are out of sight. On a phone the line that says what a param is
  sits under its row (`help`, as the form got it from `on:help`); the row one is on never moves when that line does.
-->
<script lang="ts">
  import { createEventDispatcher, getContext, onDestroy, tick } from 'svelte'
  import type { Issues } from '$lib/utils'
  import Icon from '$lib/ui/Icon.svelte'
  import Cell from './Cell.svelte'
  import {
    FOLD_AFTER, addItem, byKey, cellChanged, cellField, cellIssue, cellKey, cellLoc, copyOf, droppedValue, pathKey, putBack, removeItem,
    restoreItem, rowChanged, rowFound, rowSet, setCell, setRaw, wasText,
  } from './model'
  import type { Col, Doc, Help, Row, Section } from './model'
  import { extraField, placeholderOf, showValue, staticOptions, tagOptions } from './text'
  import type { FormField } from '$lib/types'
  import { codeSpans, isBlank } from '$lib/utils'

  export let secs: Section[]
  export let doc: Doc
  /** The engine's issues by `loc` path */
  export let issues: Issues = {}
  /** What stops the form from being sent, by cell (`problems`) */
  export let problems: Record<string, string> = {}
  /** Mark what must be filled in: on once sending was tried */
  export let strict = false
  /** Show only the rows this finds */
  export let query = ''
  /** Show only what changed */
  export let only = false
  /** The asset the form is about: its markets come first in the choices */
  export let asset: string | null = null
  /** A new item of a list, from the one it copies (null for an empty one); undefined for the form's own */
  export let seed: ((sec: Section, from: Record<string, unknown> | null) => Record<string, unknown> | undefined) | undefined = undefined
  /** Out: `query` finds nothing, so every row shows */
  export let miss = false
  /** Another table of the same form answers `query`: this one shows nothing when it finds nothing */
  export let others = false
  /** The line about the param one is on, as the form holds it: a phone shows it under that param's row */
  export let help: Help | null = null

  const dispatch = createEventDispatcher<{ change: Doc, clear: string | null, help: Help | null }>()
  const form = getContext<{ step: () => void } | undefined>('form')

  let root: HTMLElement
  /** Long sections shown in full, by id */
  let open: Record<string, boolean> = {}
  /** Rows edited since the form opened stay in sight, whatever they hold now */
  let pins = new Set<string>()

  const pin = (sec: Section, row: Row) => `${sec.id}|${row.key}`

  /** Tells this form's rows from those of another on the page */
  const uid = `pf${Math.random().toString(36).slice(2)}:`
  /** The line under a row, until another cell takes the focus: one that is no param's (a heading, the title) leaves it be */
  let hint: Help | null = null
  $: if (help?.at) hint = help.at.startsWith(uid) ? help : null
  /** Room kept above the tables for a moment, where the window could not scroll to keep a row in its place */
  let hold = 0

  function has(sec: Section, row: Row): boolean {
    return sec.cols.some(c => cellField(sec, c, row) || droppedValue(sec, c, row) !== undefined)
  }

  function rowsOf(sec: Section, q: string, changed: boolean): Row[] {
    const rows = sec.rows.filter(r => has(sec, r))
    if (changed) return rows.filter(r => rowChanged(sec, r))
    if (q) return rows.some(r => rowFound(sec, r, q)) ? rows.filter(r => r.key === sec.keyRow || rowFound(sec, r, q)) : []
    if (sec.rows.length <= FOLD_AFTER || open[sec.id]) return rows
    return rows.filter(r => pins.has(pin(sec, r)) || rowSet(sec, r, doc, issues) || sec.cols.some(c => cellKey(c, r) in problems && (strict || problems[cellKey(c, r)] !== 'required')))
  }

  function shows(sec: Section, rows: Row[], q: string, changed: boolean): boolean {
    if (changed) return rows.length > 0 || (!sec.fresh && sec.cols.some(c => c.state !== 'same'))
    if (q) return rows.length > 0
    return true
  }

  $: found = query.trim() ? secs.some(s => rowsOf(s, query.trim(), false).length > 0) : true
  $: miss = !found
  $: q = found ? query.trim() : ''
  /** Nothing here answers the search and another table does: this one stands back */
  $: away = !found && others
  $: view = away ? [] : draw(secs, q, only, open, pins, doc, problems, strict)
  /** The rows in sight. What `rowsOf` reads besides its arguments is named here, so a change of it draws them again. */
  function draw(all: Section[], find: string, changed: boolean, ..._reads: unknown[]) {
    return all.map(sec => {
      const rows = rowsOf(sec, find, changed)
      return { sec, rows, shown: shows(sec, rows, find, changed), hidden: sec.rows.filter(r => has(sec, r)).length - rows.length }
    })
  }

  function send(next: Doc) {
    if (next !== doc) dispatch('change', next)
  }

  function set(sec: Section, col: Col, row: Row, value: unknown) {
    pins = pins.add(pin(sec, row))
    dispatch('clear', cellLoc(col, row))
    send(setCell(doc, sec, col, row, value))
    // Another variant: the line at the foot says what that one is.
    if (row.tag) void tick().then(() => {
      const now = secs.find(x => x.id === sec.id)
      const at = now?.cols.find(c => pathKey(c.path) === pathKey(col.path))
      if (now && at && root.contains(document.activeElement)) say(now, at, row)
    })
  }

  /** A change made in one go: one step of the undo. */
  function once(next: Doc) {
    form?.step()
    send(next)
  }

  /** An item taken out, or marked removed: the focus stays by it, on its way back or on the way to add another. */
  async function remove(sec: Section, col: Col) {
    const at = sec.cols.indexOf(col)
    once(removeItem(doc, sec, col))
    await tick()
    const table = byKey(root, 'sec', sec.id)
    const back = table?.querySelectorAll<HTMLElement>('.ch')[at]?.querySelector<HTMLElement>('button[data-back]')
    ;(back ?? table?.querySelector<HTMLElement>('.sh .ib'))?.focus()
  }

  async function restore(sec: Section, col: Col) {
    const at = sec.cols.indexOf(col)
    once(restoreItem(doc, col))
    await tick()
    byKey(root, 'sec', sec.id)?.querySelectorAll<HTMLElement>('.ch')[at]?.querySelector<HTMLElement>('button')?.focus()
  }

  async function add(sec: Section, from: Col | null) {
    const item = seed?.(sec, from ? copyOf(from) : null) ?? (from ? copyOf(from) : undefined)
    once(addItem(doc, sec, item))
    // On to what tells the new one apart: its first cell.
    await tick()
    const first = byKey(root, 'sec', sec.id)?.querySelector('.row')?.lastElementChild?.querySelector('textarea')
    first?.focus()
    first?.select()
  }

  /** Say what a row's param is. From a cell that took the focus (`col`), the line also goes under its row on a phone. */
  function say(sec: Section, col: Col | null, row: Row) {
    const at = col ?? sec.cols.find(c => cellField(sec, c, row))
    const f = at ? cellField(sec, at, row) : null
    if (!f || !at) return
    const variant = row.tag ? sec.union?.variants.find(v => v.value === at.value[row.key]) : undefined
    const facts = [
      f.default !== undefined && f.default !== null && f.default !== '' ? `default ${showValue(f, f.default)}` : '',
      // A format by its name; a pattern is the engine's to check, not a thing to read.
      f.hint && f.hint !== 'duration' && f.hint !== 'date-time' && !/[\\^$[(]/.test(f.hint) ? `looks like ${f.hint}` : '',
    ].filter(Boolean).join(' · ')
    const named = col && sec.list ? [`${sec.title}.${col.head}`, sec.keyRow && sec.keyRow !== row.key && typeof col.value[sec.keyRow] === 'string' ? String(col.value[sec.keyRow]) : ''].filter(Boolean).join(' ') : ''
    const cell = col ? byKey(root, 'k', cellKey(col, row)) : null
    const top = cell?.getBoundingClientRect().top ?? 0
    dispatch('help', { name: row.key, item: named, about: (row.tag ? variant?.description : f.description) ?? '', facts, ...(col ? { at: uid + pin(sec, row) } : {}) })
    if (cell) void tick().then(() => steady(cell, top))
  }

  /**
   * The line under the row one was on is gone and this row moved up by its height: the window scrolls by as much, so
   * the row stays under the finger. At the top of the page, where it cannot, the room is kept for the length of the
   * tap and then let go.
   */
  function steady(cell: HTMLElement, top: number) {
    if (typeof window.scrollBy !== 'function') return
    const moved = () => Math.round(cell.getBoundingClientRect().top - top)
    if (!moved()) return
    window.scrollBy({ top: moved(), behavior: 'instant' })
    const left = -moved()
    if (left <= 0) return
    hold = left
    setTimeout(() => { hold = 0 }, 300)
  }

  /** The lists that open under a cell follow it when the room kept above is let go. */
  function settled() {
    root?.dispatchEvent(new Event('scroll'))
  }

  function about(sec: Section) {
    if (sec.field?.description) dispatch('help', { name: sec.title, item: '', about: sec.field.description, facts: '' })
  }

  /**
   * Go to the next row or column that has a cell to type in, across the tables of the page; down from the last one,
   * to the button that sends. False when there was nowhere to go.
   */
  function move(key: string, dr: number, dc: number): boolean {
    const cell = byKey(root, 'k', key)
    const row = cell?.parentElement
    if (!cell || !row) return false
    const focus = (el: Element | undefined) => {
      const t = el?.querySelector<HTMLTextAreaElement>('textarea:not(:disabled)')
      t?.focus()
      t?.select()
      return !!t
    }
    const col = [...row.children].indexOf(cell)
    if (dc) {
      for (let c = col + dc; c > 0 && c < row.children.length; c += dc) if (focus(row.children[c])) return true
      return false
    }
    const page = root.closest('[data-form-page]') ?? root
    const rows = [...page.querySelectorAll('[data-row]')]
    for (let r = rows.indexOf(row) + dr; r >= 0 && r < rows.length; r += dr) {
      const kids = rows[r].children
      if (focus(kids[Math.min(col, kids.length - 1)])) return true
    }
    if (dr > 0) page.querySelector<HTMLElement>('[data-form-bar] .btn.primary')?.focus()
    return dr > 0
  }

  /** A column's first value, beside its number while the head stays in sight: what tells it from the others. */
  function firstOf(sec: Section, col: Col): string {
    const row = sec.rows.find(r => r.key === sec.keyRow) ?? sec.rows.find(r => !r.tag) ?? sec.rows[0]
    const f = row ? cellField(sec, col, row) : null
    if (!f || !row) return ''
    return showValue(f, isBlank(col.value[row.key]) ? f.default : col.value[row.key])
  }

  /** A value that was dropped, as it read in its cell: a text without the quotes of JSON. */
  function goneText(key: string, v: unknown): string {
    return typeof v === 'string' ? v : showValue(extraField(key), v)
  }

  // ── a wide table ────────────────────────────────────────────────────────────

  /** Where a part of the page that stays in sight starts: under the bar, the shell says (`--sticky-top`) */
  let probe: HTMLElement
  const grids = new Set<() => void>()
  function onScroll() {
    for (const stick of grids) stick()
  }

  /**
   * A table that scrolls sideways says so: a fade at each side where columns are out of sight. One of several
   * columns keeps its head under the bar while the page scrolls through it.
   */
  function wide(node: HTMLElement, _cols: number) {
    const wrap = node.parentElement
    const edges = () => {
      const max = node.scrollWidth - node.clientWidth
      wrap?.classList.toggle('more-l', node.scrollLeft > 1)
      wrap?.classList.toggle('more-r', node.scrollLeft < max - 1)
    }
    const stick = () => {
      const head = node.querySelector<HTMLElement>(':scope > .hrow.many')
      if (!head) return
      const g = node.getBoundingClientRect()
      const by = Math.round(Math.max(0, Math.min((probe?.offsetHeight ?? 0) - g.top, g.height - head.offsetHeight - 48)))
      head.style.transform = by > 0 ? `translateY(${by}px)` : ''
      head.classList.toggle('stuck', by > 0)
    }
    edges()
    stick()
    node.addEventListener('scroll', edges, { passive: true })
    grids.add(stick)
    const seen = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => { edges(); stick() })
    seen?.observe(node)
    return {
      update: () => { edges(); stick() },
      destroy: () => { node.removeEventListener('scroll', edges); grids.delete(stick); seen?.disconnect() },
    }
  }
  onDestroy(() => grids.clear())

  /** A click on a param's name goes to its value. */
  function toValue(e: MouseEvent) {
    const t = (e.currentTarget as HTMLElement).parentElement?.querySelector<HTMLTextAreaElement>('textarea:not(:disabled)')
    t?.focus()
    t?.select()
  }

  function field(sec: Section, col: Col, row: Row): FormField | null {
    return cellField(sec, col, row)
  }

  function errorOf(col: Col, row: Row, f: FormField): string | undefined {
    const key = cellKey(col, row)
    const mine = problems[key]
    if (mine && (mine !== 'required' || strict)) return mine
    return cellIssue(issues, col, f)
  }

  /** A name that may wrap after its underscores and dots, never cut. */
  function parts(name: string): string[] {
    return name.split(/(?<=[_.])/)
  }
</script>

<svelte:window on:scroll={onScroll} on:resize={onScroll} />

<div class="pf" bind:this={root}>
  <div class="probe" bind:this={probe} aria-hidden="true"></div>
  <div class="hold" class:on={hold > 0} style="height: {hold}px" on:transitionend={settled}></div>
  {#each view as { sec, rows, shown, hidden } (sec.id)}
    {#if shown}
      <section data-sec={sec.id}>
        {#if sec.title}
          <!-- The heading says what the group is for at the foot of the form, as a cell does. -->
          <!-- svelte-ignore a11y-no-static-element-interactions -->
          <div class="sh" on:mouseenter={() => about(sec)}>
            <h2>{#each parts(sec.title) as part, i}{#if i}<wbr />{/if}{part}{/each}</h2>
            {#if sec.list}
              <button type="button" class="ib" title="Add one to {sec.title}" aria-label="Add one to {sec.title}" on:focus={() => about(sec)} on:click={() => add(sec, null)}><Icon name="plus" size={14} /></button>
            {/if}
            {#each sec.issues as issue}<span class="serr" role="alert">{issue}</span>{/each}
          </div>
        {/if}
        {#if sec.cols.length && (rows.length || sec.list)}
          {@const many = sec.list && sec.cols.length > 1}
          <!-- A list of one item is as wide as a table that is no list: every table of one column ends at the same edge. -->
          <div class="wrap" class:one={!many}>
          <div class="grid" class:one={!many} style="--n: {sec.cols.length}" use:wide={sec.cols.length}>
            {#if sec.list}
              <div class="hrow" class:many>
                <div></div>
                {#each sec.cols as col (pathKey(col.path))}
                  {@const what = `${sec.title} ${col.head}`}
                  <div class="ch" class:new={col.state === 'new' && !sec.fresh} class:gone={col.state === 'removed'}>
                    <!-- One item needs no number: there is nothing to tell it from. -->
                    {#if many}<span class="n">{col.head}</span>{/if}
                    {#if col.state === 'removed'}<span>removed</span>{:else if col.state === 'new' && !sec.fresh}<span>new</span>{/if}
                    <span class="grow"></span>
                    {#if col.state === 'removed'}
                      <button type="button" class="ib" data-back title="Put back" aria-label="Put back {what}" on:click={() => restore(sec, col)}><Icon name="arrow-counter-clockwise" size={14} /></button>
                    {:else}
                      <button type="button" class="ib" title="Duplicate" aria-label="Duplicate {what}" on:click={() => add(sec, col)}><Icon name="copy" size={14} /></button>
                      <button type="button" class="ib" title="Remove" aria-label="Remove {what}" on:click={() => remove(sec, col)}><Icon name="x" size={14} /></button>
                    {/if}
                    <!-- While the head stays in sight over rows further down, it says which item each column is. -->
                    {#if many}<span class="first" aria-hidden="true"><span class="n" class:struck={col.state === 'removed'}>{col.head}</span> {firstOf(sec, col)}</span>{/if}
                  </div>
                {/each}
              </div>
            {/if}
            {#each rows as row (row.key)}
              <!-- svelte-ignore a11y-no-static-element-interactions -->
              <div class="row" data-row data-hit={q && rowFound(sec, row, q) ? '' : undefined} on:mouseenter={() => { if (!root.contains(document.activeElement)) say(sec, null, row) }}>
                <!-- svelte-ignore a11y-click-events-have-key-events -->
                <div class="nm" on:click={toValue}>{#each parts(row.key) as part, i}{#if i}<wbr />{/if}{part}{/each}</div>
                {#each sec.cols as col (pathKey(col.path))}
                  {@const f = field(sec, col, row)}
                  {@const key = cellKey(col, row)}
                  {@const gone = droppedValue(sec, col, row)}
                  {#if f}
                    <Cell
                      field={f} value={col.value[row.key]} raw={doc.raw[key]} placeholder={placeholderOf(f)} k={key} {asset}
                      label="{row.key}{sec.title ? `, ${sec.title}${sec.list ? ` ${col.head}` : ''}` : ''}"
                      options={row.tag && sec.union ? tagOptions(sec.union) : staticOptions(f)}
                      was={cellChanged(sec, col, row) && col.base ? wasText(f, col.base[row.key]) : null}
                      error={errorOf(col, row, f)} disabled={col.state === 'removed'}
                      on:step={() => form?.step()}
                      on:set={e => set(sec, col, row, e.detail)}
                      on:raw={e => send(setRaw(doc, col, row, e.detail))}
                      on:back={() => once(putBack(doc, sec, col, row))}
                      on:move={e => { if (move(key, e.detail.dr, e.detail.dc)) e.preventDefault() }}
                      on:enter={() => say(sec, col, row)}
                    />
                  {:else if gone !== undefined}
                    <div class="cell na">
                      <button type="button" class="was" tabindex="-1" title="Put back {goneText(row.key, gone)}" aria-label="{row.key}, {sec.title} {col.head} was {goneText(row.key, gone)}: put it back, with its variant" on:click={() => once(putBack(doc, sec, col, row))}>{goneText(row.key, gone)}</button>
                    </div>
                  {:else}
                    <div class="cell na"></div>
                  {/if}
                {/each}
              </div>
              {#if hint && hint.at === uid + pin(sec, row) && (hint.about || hint.facts)}
                <p class="hint" data-hint>{#each codeSpans(hint.about) as part}{#if part.code}<code>{part.text}</code>{:else}{part.text}{/if}{/each}{#if hint.facts}<span class="facts">{hint.about ? ' · ' : ''}{hint.facts}</span>{/if}</p>
              {/if}
            {/each}
            {#if !q && !only && sec.rows.length > FOLD_AFTER && (hidden > 0 || open[sec.id])}
              <button type="button" class="fold" aria-expanded={!!open[sec.id]} on:click={() => { open = { ...open, [sec.id]: !open[sec.id] }; if (!open[sec.id]) pins = new Set() }}>
                {open[sec.id] ? 'only what is set' : `+ ${hidden} at default`}
              </button>
            {/if}
          </div>
          </div>
        {/if}
      </section>
    {/if}
  {/each}
</div>

<style>
  .pf { --f-row: 32px; --f-tap: 28px; --f-name: 216px; display: flex; flex-direction: column; }
  section + section { margin-top: 22px; }
  .sh { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; min-height: var(--f-tap); margin-bottom: 6px; }
  .probe { position: absolute; visibility: hidden; width: 0; height: var(--sticky-top, 0px); pointer-events: none; }
  .hold { height: 0; }
  .hold:not(.on) { transition: height var(--t-enter) var(--ease-out); }
  h2 { font: 600 12.5px/1.4 var(--font-data); color: var(--text); overflow-wrap: anywhere; }
  .serr { flex-basis: 100%; font-size: 12px; color: var(--red-text); overflow-wrap: anywhere; }

  /* One row per param, one column per item. A table of many columns scrolls sideways inside itself; the names stay. */
  .wrap { position: relative; }
  .grid { --cmin: 184px; --cmax: 236px; display: flex; flex-direction: column; gap: 1px; overflow-x: auto; margin-left: -14px; padding: 0 0 1px 14px; }
  .grid.one { --cmin: 236px; --cmax: 384px; }
  /* A table of several columns starts where the page does and takes the room to its right, up to the window's edge. */
  .wrap:not(.one) {
    width: max-content;
    max-width: max(100%, calc(50vw + min(var(--page-width), 100vw - 2 * var(--pad-x)) / 2 - var(--pad-x) - 16px));
  }
  /* Columns out of sight at a side: the table fades there. On the left the fade is on the names, which stay. */
  .wrap::after, .nm::after, .hrow > div:first-child::after {
    content: ''; position: absolute; top: 0; bottom: 0; width: 28px; pointer-events: none; opacity: 0; transition: opacity var(--t-fast);
  }
  .wrap::after { right: 0; z-index: 4; background: linear-gradient(to left, var(--bg), transparent); }
  /* Narrower than a cell's padding: it never lies over the start of a value, which would read as grey, as a default does. */
  .nm::after, .hrow > div:first-child::after { left: 100%; width: 8px; background: linear-gradient(to right, var(--bg), transparent); }
  .wrap:global(.more-r)::after, .wrap:global(.more-l) .nm::after, .wrap:global(.more-l) .hrow > div:first-child::after { opacity: 1; }
  .row, .hrow {
    display: grid; grid-template-columns: var(--f-name) repeat(var(--n), minmax(var(--cmin), var(--cmax))); gap: 1px;
    min-width: calc(var(--f-name) + var(--n) * (var(--cmin) + 1px));
  }
  .nm {
    position: sticky; left: 0; z-index: 1; display: flex; flex-wrap: wrap; align-items: flex-start; align-content: flex-start; min-height: var(--f-row); padding: calc((var(--f-row) - 18px) / 2) 12px 6px 0;
    background: var(--bg); box-shadow: -14px 0 0 var(--bg); font: 12.5px/18px var(--font-data); color: var(--text-soft);
  }
  .nm { cursor: default; }
  .nm::before { content: '›'; position: absolute; left: -12px; color: var(--accent-text); opacity: 0; }
  .row:focus-within .nm { color: var(--text); }
  .row:focus-within .nm::before { opacity: 1; }
  .na { min-height: var(--f-row); display: flex; align-items: center; }
  .na .was {
    min-height: var(--f-row); padding: 0 10px; border: 0; background: none; cursor: pointer; text-align: left;
    color: var(--accent-text); font: 400 13px/18px var(--font-data); text-decoration: line-through; overflow-wrap: anywhere;
  }
  .na .was:hover { color: var(--text); }
  /* What the param one is on is, under its row: a phone has no room for it at the foot of the window. */
  .hint { display: none; }
  .hint code { font: 12px var(--font-data); color: var(--text-soft); }
  .hint .facts { color: var(--muted-2); }

  .hrow > div { display: flex; align-items: center; gap: 8px; min-height: var(--f-tap); padding-left: 10px; font: 600 11px var(--font-data); letter-spacing: 0.04em; color: var(--muted-2); }
  .hrow > div:first-child { position: sticky; left: 0; z-index: 1; background: var(--bg); box-shadow: -14px 0 0 var(--bg); }
  /* Held under the bar while the page scrolls through the table (`wide`). */
  .hrow.many { position: relative; z-index: 3; }
  .hrow.many:global(.stuck) > div { background: var(--bg); box-shadow: 0 1px 0 var(--border); }
  .hrow.many:global(.stuck) > div:first-child { box-shadow: -14px 0 0 var(--bg), 0 1px 0 var(--border); }
  .ch { position: relative; }
  .first {
    display: none; position: absolute; inset: 0 0 auto 0; min-height: 100%; padding: calc((var(--f-tap) - 16px) / 2) 8px calc((var(--f-tap) - 16px) / 2) 10px;
    background: var(--bg); box-shadow: 0 1px 0 var(--border); font: 500 11px/16px var(--font-data); letter-spacing: 0; color: var(--text-soft); overflow-wrap: anywhere;
  }
  .first .n { font-weight: 600; letter-spacing: 0.04em; color: var(--muted-2); margin-right: 6px; }
  .first .struck { text-decoration: line-through; }
  .hrow:global(.stuck) .first { display: block; }
  .ch.new { color: var(--blue-text); }
  .ch.gone .n { text-decoration: line-through; }
  .grow { flex: 1; }
  .ib {
    flex: none; width: var(--f-tap); height: var(--f-tap); display: grid; place-items: center; border: 0; border-radius: var(--radius);
    background: none; color: var(--muted-2); cursor: pointer; transition: background-color var(--t-fast);
  }
  .ib:hover, .ib:focus-visible { color: var(--text); background: var(--surface-2); }
  .fold {
    position: sticky; left: 0; align-self: flex-start; min-height: var(--f-tap); margin-top: 2px; padding: 0; border: 0; background: none; cursor: pointer;
    font: 12.5px var(--font-data); color: var(--muted);
  }
  .fold:hover { color: var(--text); }

  @media (max-width: 768px) {
    .pf { --f-row: 44px; --f-tap: 40px; --f-name: 124px; }
    .wrap, .wrap:not(.one) { width: auto; max-width: none; }
    .wrap:not(.one) { margin-right: calc(-1 * var(--pad-x)); }
    .grid { --cmin: 196px; --cmax: 196px; padding-right: var(--pad-x); scroll-snap-type: x proximity; scroll-padding-left: calc(var(--f-name) + 15px); }
    .grid :global(.cell), .ch { scroll-snap-align: start; }
    .grid.one { --cmin: 0px; --cmax: 1fr; padding-right: 0; }
    .hint { display: block; position: sticky; left: 0; padding: 6px 0 10px; font-size: 12.5px; line-height: 18px; color: var(--muted); overflow-wrap: anywhere; }
    .na .was { min-width: 40px; }
  }
</style>
