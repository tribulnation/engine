<!-- The top of one task's or one stack's page: its mark, its name, one line about it, and the one or two things
     to do with it. The state is said once, here. Slots: default (the name), `meta` (the line), `actions`. -->
<script lang="ts">
  import Mark from './Mark.svelte'
  import type { MarkKind } from './Mark.svelte'

  /** Null while it loads: its place is kept */
  export let mark: { kind: MarkKind, label: string } | null = null
  /** The page is about nothing that has a state ("No such task"): no place is kept for a mark */
  export let bare = false
</script>

<header class="head" class:bare>
  {#if mark}<Mark kind={mark.kind} label={mark.label} />{/if}
  <h1><slot /></h1>
  {#if $$slots.actions}<div class="acts"><slot name="actions" /></div>{/if}
  {#if $$slots.meta}<p class="meta"><slot name="meta" /></p>{/if}
</header>

<style>
  .head { display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; grid-template-areas: 'mark title acts' '. meta acts'; column-gap: 12px; align-items: start; }
  .head.bare { grid-template-areas: 'title title acts' 'meta meta acts'; }
  .head > :global(.mark) { grid-area: mark; margin-top: 7px; }
  h1 { grid-area: title; min-width: 0; font-family: var(--font-data); font-size: 20px; line-height: 30px; font-weight: 600; letter-spacing: -0.01em; overflow-wrap: anywhere; }
  h1 :global(.p) { font-weight: 400; color: var(--muted); }
  .acts { grid-area: acts; display: flex; align-items: center; gap: 8px; }
  .meta { grid-area: meta; margin-top: 2px; font-size: 13px; color: var(--muted); overflow-wrap: anywhere; }
  .meta :global(.bad) { color: var(--red-text); }
  .meta :global(.warn) { color: var(--yellow-text); }
  .meta :global(a) {
    font-family: var(--font-data); font-size: 12.5px; color: var(--text-soft); overflow-wrap: anywhere;
    text-decoration: underline; text-decoration-color: var(--border-2); text-underline-offset: 4px;
  }
  .meta :global(a:hover) { color: var(--accent-text); text-decoration-color: currentColor; }
  /* A dot between the parts of the line, written with a space on each side. */
  .meta :global(.sep) { margin: 0 0.2em; color: var(--muted-2); }
  .meta :global(.number-unit) { color: inherit; font-size: inherit; }

  @media (max-width: 768px) {
    .head { grid-template-columns: 16px minmax(0, 1fr); grid-template-areas: 'mark title' '. meta' '. acts'; }
    .head.bare { grid-template-areas: 'title title' 'meta meta' 'acts acts'; }
    h1 { font-size: 18px; line-height: 28px; }
    .head > :global(.mark) { margin-top: 6px; }
    .acts { margin-top: 14px; flex-wrap: wrap; }
    /* A link in the line is a full-height target for a thumb, without making the line taller. */
    .meta :global(a) { display: inline-block; padding: 11px 0; margin: -11px 0; min-width: 40px; }
  }
</style>
