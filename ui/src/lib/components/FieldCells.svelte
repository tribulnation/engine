<!--
  Some fields of one object as the cells of a grid: a `FieldRow` each, toggles next to each
  other sharing one cell as a pair of chips, each on or off (`fieldCells`: buy and sell, under
  the label "Sides"). `quiet` is for optional inputs: their labels are
  lighter. Fires `change` with `{key, value}`; `drafts` says which hold unfinished text.
-->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import type { FormField } from '$lib/types'
  import { fieldCells, fieldIssue, fieldTip, hasIssueAt, labelText, pairLabel } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import FieldRow from './FieldRow.svelte'

  export let fields: FormField[]
  /** The object the fields are of */
  export let item: Record<string, unknown>
  /** Each input's id is `<id>-<key>` */
  export let id: string
  export let issues: Issues = {}
  /** The object's `loc` path: empty for the root; null for none, so no issues */
  export let at: string | null = ''
  export let quiet = false
  /** Out: inputs holding unfinished text, by key */
  export let drafts: Record<string, boolean> = {}

  const dispatch = createEventDispatcher<{ change: { key: string, value: unknown } }>()

  $: cells = fieldCells(fields)
  /** A toggle left alone follows its default. */
  const on = (f: FormField, v: unknown) => v === undefined ? !!f.default : !!v
  $: pathOf = (key: string) => at === null ? null : at ? `${at}.${key}` : key
</script>

{#if fields.length}
  <div class="fc fgrid" class:quiet>
    {#each cells as cell (cell[0].key)}
      {#if cell.length > 1}
        <div class="fc-toggles" class:long={cell.reduce((n, f) => n + labelText(f).length, 0) > 10}>
          {#if pairLabel(cell)}<div class="fl fc-lbl">{pairLabel(cell)}</div>{/if}
          <div class="fc-pair seg" role="group" aria-label={pairLabel(cell) || undefined}>
            {#each cell as f (f.key)}
              <label class="fc-chip" class:on={on(f, item[f.key])} class:invalid={hasIssueAt(issues, pathOf(f.key))} title={fieldTip(f)}>
                <input type="checkbox" id="{id}-{f.key}" checked={on(f, item[f.key])} on:change={e => dispatch('change', { key: f.key, value: e.currentTarget.checked })} />
                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 12l6 6L20 6"/></svg>
                {labelText(f)}
              </label>
            {/each}
          </div>
          <div class="fc-errs">
            {#each cell as f (f.key)}
              {@const p = pathOf(f.key)}
              {@const issue = p !== null ? fieldIssue(issues, p, f) : undefined}
              {#if issue}<div class="ferr">{labelText(f)}: {issue}</div>{/if}
            {/each}
          </div>
        </div>
      {:else}
        {@const f = cell[0]}
        <FieldRow
          field={f}
          id="{id}-{f.key}"
          value={item[f.key]}
          {issues}
          path={pathOf(f.key)}
          bind:incomplete={drafts[f.key]}
          on:change={e => dispatch('change', { key: f.key, value: e.detail })}
          on:keydown
        />
      {/if}
    {/each}
  </div>
{/if}

<style>
  .fc > :global(.field.group) { margin-top: var(--s1); }
  .fc.quiet > :global(.field:not(.group) .fl) { color: var(--text-3); }
  /* A pair of toggles sits on the inputs' row of the grid. */
  .fc-toggles { display: grid; grid-template-rows: subgrid; grid-row: span 3; row-gap: 0; min-width: 0; }
  .fc-toggles.long { grid-column: span 2; }
  .fc-lbl { grid-row: 1; align-self: end; }
  .fc.quiet .fc-lbl { color: var(--text-3); }
  .fc-pair { grid-row: 2; width: fit-content; }
  .fc-errs { grid-row: 3; }
  .fc-chip {
    display: inline-flex; align-items: center; gap: 5px; height: 28px; padding: 0 var(--s3);
    border: 1px solid transparent; border-radius: 5px; position: relative;
    font-size: var(--fs-sm); color: var(--text-3); cursor: pointer; white-space: nowrap;
  }
  .fc-chip input { position: absolute; inset: 0; opacity: 0; cursor: pointer; margin: 0; }
  .fc-chip svg { opacity: 0; }
  .fc-chip.on { background: var(--bg); color: var(--text); border-color: var(--border-strong); font-weight: 600; }
  .fc-chip.on svg { opacity: 1; color: var(--green); }
  .fc-chip:has(input:focus-visible) { border-color: var(--accent-line); }
  .fc-chip.invalid { border-color: var(--red); }
  @media (max-width: 720px) {
    .fc-chip { height: 40px; }
  }
</style>
