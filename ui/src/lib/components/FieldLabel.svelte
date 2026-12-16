<!--
  Label of a param field: its name in plain words and a mark when it is required (an input
  only: a group heads a section, which can't be left out). Its type,
  default and description are on hover (`fieldTip`); the input shows the default as its
  placeholder and its unit (bps, USD) at its end. A group's label (a nested model or a list)
  is a heading, with its description behind a "?" toggle when `help` is on (`open`: shown
  from the start).
-->
<script lang="ts">
  import type { FormField } from '$lib/types'
  import { codeSpans, fieldTip, isGroup, labelText } from '$lib/utils'

  export let field: FormField
  /** The input it labels */
  export let id: string
  /** A top-level group heads a section of the form */
  export let section = false
  /** Offer the description behind a toggle (for a group: an input shows its own on focus) */
  export let help = false
  /** Start with the description shown (an empty group says what it is for) */
  export let open = false

  $: group = isGroup(field) || !!field.item
  let shown = open && help && (isGroup(field) || !!field.item)
</script>

<div class="fl-row" class:fl-group={group} class:fl-section={section && group}>
  <label class="fl" for={id} title={fieldTip(field)}>
    <span class="fl-text">{labelText(field)}</span>{#if field.required && !group}<span class="fl-req" title="Required" aria-label="required">*</span>{/if}
  </label>
  {#if help && group && field.description}
    <button type="button" class="fl-help" aria-expanded={shown} aria-label="About {labelText(field)}" title="What this is" on:click={() => (shown = !shown)}>?</button>
  {/if}
</div>
{#if shown && group && field.description}
  <div class="fhelp fl-about">{#each codeSpans(field.description) as part}{#if part.code}<code>{part.text}</code>{:else}{part.text}{/if}{/each}</div>
{/if}

<style>
  .fl-row { display: flex; align-items: center; gap: var(--s2); min-width: 0; }
  .fl-help {
    width: 18px; height: 18px; margin-bottom: 6px; flex-shrink: 0; border-radius: 50%;
    border: 1px solid var(--border-strong); background: none; color: var(--text-3);
    font-size: var(--fs-label); font-weight: 700; line-height: 1; cursor: pointer; position: relative;
  }
  /* The tap target is 40px whatever the button's size. */
  .fl-help::after { content: ''; position: absolute; inset: -11px; }
  .fl-help:hover, .fl-help[aria-expanded='true'] { color: var(--text); border-color: var(--text-3); }
  .fl-about { margin: 0 0 var(--s2); max-width: 70ch; }
  .fl-about code { font-family: var(--mono); font-size: .92em; color: var(--text-2); }
</style>
