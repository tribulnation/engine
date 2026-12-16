<!--
  One field of a form of params: its label, its input (`FieldInput`) and the issue it shows
  at its `loc` path (`fieldIssue`), on a full row of the grid for a group, a list, a market
  or JSON. A toggle has its name beside it instead of a label above. An input's description
  shows under it, in the flow (what follows moves down, nothing is covered), for the one
  field of the page last typed in or clicked: it stays until another takes over, so a click
  on a button elsewhere moves nothing under the pointer. With `help`, a group's is behind a
  "?" by its heading, open from the start while the group is empty and the text is short. A number whose 0 means
  something (`zeroNote`: "Only closes a short") says so under it. Fires `change` with the
  new value.
-->
<script context="module" lang="ts">
  import { writable } from 'svelte/store'

  /** The id of the one field whose description shows. */
  const described = writable<string | null>(null)
</script>

<script lang="ts">
  import { onDestroy } from 'svelte'
  import type { FormField } from '$lib/types'
  import { codeSpans, fieldIssue, fieldTip, isBlank, isGroup, isRecord, isWide, labelText, zeroNote } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import FieldInput from './FieldInput.svelte'
  import FieldLabel from './FieldLabel.svelte'

  export let field: FormField
  export let id: string
  export let value: unknown = undefined
  /** Validation issues by `loc` path */
  export let issues: Issues = {}
  /** This field's `loc` path; null for one that has none yet (in an empty row), so no issues */
  export let path: string | null = null
  /** A top-level field: a group heads a section, with its description behind a toggle */
  export let help = false
  /** Out: a number or JSON input holds unfinished text */
  export let incomplete = false
  let className = ''
  export { className as class }

  /** Inputs with a Browse button beside them: a full row on a phone, so the id stays readable */
  const PICKERS = new Set(['account', 'exchange', 'market'])

  $: issue = path !== null ? fieldIssue(issues, path, field) : undefined
  /** A number input holding text that isn't a number marks itself; a group or JSON input says so its own way. */
  $: unfinished = incomplete && !isGroup(field) && !field.json
  $: group = isGroup(field) || !!field.item
  $: toggle = field.type === 'boolean'
  $: note = issue ? undefined : zeroNote(field, value)
  $: about = !group && !issue && $described === id ? field.description : undefined
  /** A group with nothing in it yet says what it is for, when that takes a line or two; a longer text waits behind the "?". */
  const empty = (field.description?.length ?? 0) <= 120 && (isBlank(value) || (Array.isArray(value) && value.length === 0) || (isRecord(value) && Object.keys(value).length === 0))

  /** Typing in the input shows its description at once; a click (a choice, a toggle) once it is done. */
  function describe(e: Event) {
    if (group || !field.description) return
    if (e.type === 'focusin' && !(e.target instanceof HTMLInputElement && e.target.type === 'text') && !(e.target instanceof HTMLTextAreaElement)) return
    described.set(id)
  }
  onDestroy(() => described.update(d => d === id ? null : d))

  /**
   * A description may be wider than its field: it reaches over the cells beside it on its row,
   * up to the grid's edge or to the first of them that has a line of its own under its input.
   */
  function within(node: HTMLElement, _text?: string) {
    const cell = node.closest<HTMLElement>('.field')
    const grid = cell?.parentElement
    const place = () => {
      if (!cell || !grid) return
      const at = cell.getBoundingClientRect()
      let right = grid.getBoundingClientRect().right
      for (const el of grid.children) {
        const r = el.getBoundingClientRect()
        const under = el.querySelector(':scope > .f-bot, :scope > .fc-errs')
        if (el !== cell && Math.abs(r.top - at.top) < 2 && r.left > at.left && under?.textContent?.trim()) right = Math.min(right, r.left - 12)
      }
      node.style.maxWidth = `min(52ch, ${Math.max(at.width, right - at.left)}px)`
    }
    place()
    const seen = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(place)
    if (grid) seen?.observe(grid)
    return { update: place, destroy: () => seen?.disconnect() }
  }
</script>

<!-- The field only listens to what its own controls do; a key press on one of them fires its click. -->
<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-static-element-interactions -->
<div
  class="field {className}"
  class:wide={isWide(field)}
  class:picker={PICKERS.has(field.type)}
  class:group
  class:toggle
  class:choice={field.type === 'enum'}
  class:bad={!!issue}
  title={toggle ? fieldTip(field) : undefined}
  on:focusin={describe}
  on:click={describe}
>
  <div class="f-top">{#if !toggle}<FieldLabel {field} {id} section={help} {help} open={empty} />{/if}</div>
  <div class="f-in">
    <FieldInput
      {field}
      {id}
      {value}
      invalid={!!issue || unfinished}
      inline={toggle ? labelText(field) : undefined}
      {issues}
      {path}
      bind:incomplete
      on:change
      on:keydown
    />
  </div>
  <div class="f-bot">
    {#if issue}<div class="ferr">{issue}</div>{/if}
    {#if note}<div class="fnote">{note}</div>{/if}
    {#if about}
      <div class="fhelp about" role="note" use:within={about}>{#each codeSpans(about) as part}{#if part.code}<code>{part.text}</code>{:else}{part.text}{/if}{/each}</div>
    {/if}
  </div>
</div>

<style>
  /* An input's description: under it, in the flow. Wider than a narrow field, over the empty cells beside it. */
  .about { width: max-content; max-width: 100%; margin: 4px 0 var(--s1); line-height: 1.45; color: var(--text-2); }
  .about code { font-family: var(--mono); font-size: .92em; color: var(--text); }
  /* What a 0 does: worth a line of its own, since the input alone doesn't say. */
  .fnote { font-size: var(--fs-label); color: var(--yellow); margin-top: 4px; line-height: 1.35; }
</style>
