<!--
  The inputs of one object's fields, in the order a reader needs them (`fieldTiers`): what
  must be filled in, then the optional inputs (lighter), then its groups. With `fold` (a
  model of many optional fields, a process's `params`), only the fields set when the form
  opened and the ones with an issue show, the rest behind one expander that says how many
  ("34 optional settings · defaults"); a field doesn't move while it is edited. Fires `change` with
  `{key, value}`; `incomplete` is true while an input holds unfinished text.
-->
<script lang="ts">
  import type { FormField } from '$lib/types'
  import { fieldTiers, foldLabel, hasIssueAt, isSet } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import FieldCells from './FieldCells.svelte'

  export let fields: FormField[]
  /** The object the fields are of */
  export let item: Record<string, unknown>
  /** Each input's id is `<id>-<key>` */
  export let id: string
  export let issues: Issues = {}
  /** The object's `loc` path: empty for the root; null for none, so no issues */
  export let at: string | null = ''
  export let fold = false
  /** Out: an input holds unfinished text */
  export let incomplete = false

  /** Inputs holding unfinished text, by key */
  let drafts: Record<string, boolean> = {}
  /** The fields a folded form shows: set when it opened, or with an issue since. They stay. */
  let pinned = new Set(fold ? fields.filter(f => isSet(f, item[f.key])).map(f => f.key) : [])
  let open = false
  /** The folded inputs are made when first shown, and kept: closing doesn't drop what was typed. */
  let made = false

  const pathOf = (key: string) => at === null ? null : at ? `${at}.${key}` : key

  // Inputs that are gone (another variant's) drop their unfinished text.
  $: prune(fields)
  function prune(now: FormField[]) {
    const gone = Object.keys(drafts).filter(k => !now.some(f => f.key === k))
    if (gone.length) drafts = Object.fromEntries(Object.entries(drafts).filter(([k]) => !gone.includes(k)))
  }
  $: incomplete = fields.some(f => drafts[f.key])

  $: if (fold) {
    const bad = fields.filter(f => !pinned.has(f.key) && hasIssueAt(issues, pathOf(f.key)))
    if (bad.length) pinned = new Set([...pinned, ...bad.map(f => f.key)])
  }
  $: shown = fold ? fields.filter(f => pinned.has(f.key)) : fields
  $: rest = fold ? fields.filter(f => !pinned.has(f.key)) : []
  $: tiers = fieldTiers(shown)
  $: restSet = rest.filter(f => isSet(f, item[f.key])).length
  // Unfinished text in a folded input keeps it in sight.
  $: if (rest.some(f => drafts[f.key])) open = true
  $: if (open) made = true
</script>

<div class="fgr">
  <FieldCells fields={tiers.main} {item} {id} {issues} {at} bind:drafts on:change on:keydown />
  <FieldCells fields={tiers.optional} {item} {id} {issues} {at} quiet={!fold} bind:drafts on:change on:keydown />
  <FieldCells fields={tiers.groups} {item} {id} {issues} {at} bind:drafts on:change on:keydown />
  {#if rest.length}
    <details class="fgr-more" bind:open>
      <summary>{foldLabel(rest.length, restSet)}</summary>
      {#if made}
        <FieldCells fields={rest} {item} {id} {issues} {at} quiet bind:drafts on:change on:keydown />
      {/if}
    </details>
  {/if}
</div>

<style>
  .fgr { display: flex; flex-direction: column; gap: var(--s3); min-width: 0; }
  .fgr-more > summary {
    cursor: pointer; width: fit-content; font-size: var(--fs-sm); color: var(--text-2);
    padding: var(--s1) 0; min-height: 28px; display: flex; align-items: center; gap: var(--s2);
    list-style: none;
  }
  .fgr-more > summary::-webkit-details-marker { display: none; }
  .fgr-more > summary::before {
    content: ''; width: 6px; height: 6px; border-right: 1.5px solid currentColor; border-bottom: 1.5px solid currentColor;
    transform: rotate(-45deg); transition: transform .12s; margin-right: 2px;
  }
  .fgr-more[open] > summary::before { transform: rotate(45deg); }
  .fgr-more > summary:hover { color: var(--text); }
  .fgr-more[open] > summary { margin-bottom: var(--s2); }
  @media (max-width: 720px) {
    .fgr-more > summary { min-height: 40px; }
  }
</style>
