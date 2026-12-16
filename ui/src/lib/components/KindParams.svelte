<!--
  A class stack's params as a form, from its kind's schema: an input per field (nested
  objects, lists of objects and JSON for free dicts included), each with the issues the
  last plan found at its `loc` path; issues no field shows are listed on top. Nothing is
  sent from here: the caller sends `pruneValues(values, fields)`, only what differs from
  the defaults. Its asset (`formAsset`) puts that asset's markets first in its market pickers.
-->
<script lang="ts">
  import { setContext } from 'svelte'
  import { writable } from 'svelte/store'
  import { FORM_ASSET, formAsset } from '$lib/assets'
  import type { FormField, StackKind } from '$lib/types'
  import { pathWords, PRUNED_FORM, strayIssues } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import FieldRow from './FieldRow.svelte'
  import Markdown from './Markdown.svelte'

  export let kind: StackKind
  export let fields: FormField[]
  export let values: Record<string, unknown>
  /** Issues by `loc` path, from the last plan and unfinished inputs */
  export let issues: Issues = {}
  /** Fields holding unfinished text, by key */
  export let incomplete: Record<string, boolean> = {}

  // Sent pruned: a nested object's blank inputs show its field's default.
  setContext(PRUNED_FORM, true)
  const asset = writable<string | null>(null)
  setContext(FORM_ASSET, asset)
  $: asset.set(formAsset(fields, values))

  $: stray = Object.entries(strayIssues(issues, fields, values))

  function setValue(key: string, v: unknown) {
    values = { ...values, [key]: v }
  }
</script>

<div class="kp fgrid">
  {#if kind.doc}<div class="kp-doc"><Markdown content={kind.doc} /></div>{/if}
  {#if stray.length}
    <div class="alert">
      {#each stray as [path, msg] (path)}<div><span class="mono">{path ? pathWords(path) : 'params'}</span>: {msg}</div>{/each}
    </div>
  {/if}
  {#if fields.length === 0}<div class="muted none">No params.</div>{/if}
  {#each fields as f (f.key)}
    <FieldRow
      class="fg"
      field={f}
      id="kp-{f.key}"
      value={values[f.key]}
      {issues}
      path={f.key}
      help
      bind:incomplete={incomplete[f.key]}
      on:change={e => setValue(f.key, e.detail)}
    />
  {/each}
</div>

<style>
  /* The same columns as inside a maker's card, so inputs are one width down the page. */
  .kp > .kp-doc, .kp > :global(.alert), .kp > .none { grid-column: 1 / -1; }
  .kp-doc { font-size: var(--fs-sm); color: var(--text-2); margin-bottom: var(--s3); }
  .kp > :global(.alert) { margin-bottom: var(--s3); }
  /* Each group (the hedger, the makers) is a section of the form, under a rule. */
  .kp > :global(.field.group) { border-top: 1px solid var(--border); padding-top: var(--s4); margin-bottom: var(--s5); }
  .kp > :global(.field.group > .fl-row) { margin-bottom: var(--s1); }
  .none { font-size: var(--fs-sm); padding-bottom: var(--s3); }
</style>
