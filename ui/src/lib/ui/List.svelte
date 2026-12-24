<!-- A list of tasks or stacks: one line a thing, a second only when something is wrong with it. Each child is an
     `<li>` holding one `a.row` (or `button.row`) with, in order: a `Mark`, `.name`, then as needed `.of` (what it
     belongs to; `.long` puts a long one under the name on a phone), `.when` (since when, or a word on its state;
     `.inline` keeps it beside the name on a phone) and last `.why` (the one line that says what is wrong).
     `solo` leaves the `.of` column out. Up and Down move through the rows (`listKeys`). -->
<script lang="ts">
  import { listKeys } from './listKeys'

  /** What the list holds, for screen readers: "Tasks" */
  export let label: string
  export let solo = false
</script>

<ul class="list" class:solo aria-label={label} use:listKeys><slot /></ul>

<style>
  .list { list-style: none; border-top: 1px solid var(--border); --of: 150px; }
  .list.solo { --of: 0px; }
  .list :global(.row) {
    display: grid; grid-template-columns: 16px minmax(0, 1fr) var(--of) minmax(132px, auto); column-gap: 12px; align-items: start;
    width: 100%; min-height: 38px; padding: 8px 8px 7px; line-height: 22px; text-align: left;
    border-bottom: 1px solid var(--border-soft); transition: background-color var(--t-fast);
  }
  .list :global(.row:hover) { background: var(--row-hover); }
  .list :global(.row:focus-visible) { outline-offset: -2px; }
  .list :global(.row > .mark) { grid-column: 1; grid-row: 1; margin-top: 3px; }
  .list :global(.name) { grid-column: 2; grid-row: 1; min-width: 0; font-family: var(--font-data); font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
  .list :global(.name .p) { font-weight: 400; color: var(--muted); }
  .list :global(.row.off .name), .list :global(.row.off .name .p) { color: var(--muted-2); font-weight: 400; }
  .list :global(.of) { grid-column: 3; grid-row: 1; min-width: 0; font-family: var(--font-data); font-size: 12px; color: var(--muted-2); overflow-wrap: anywhere; }
  .list :global(.when) { grid-column: 4; grid-row: 1; font-size: 12.5px; color: var(--muted); text-align: right; }
  .list :global(.when.warn), .list :global(.why.warn) { color: var(--yellow-text); }
  .list :global(.why) { grid-column: 2 / -1; grid-row: 2; font-family: var(--font-data); font-size: 12px; line-height: 1.5; overflow-wrap: anywhere; padding-bottom: 1px; }
  .list :global(.why.bad) { color: var(--red-text); }
  /* A relative time reads as text here, not as a figure of a table. */
  .list :global(.when .number-unit) { color: inherit; font-size: inherit; }
  .list :global(.row.more) { color: var(--muted); font-size: 12.5px; }
  .list :global(.row.more > span) { grid-column: 2 / -1; }
  .list :global(.row.more > .caret) { justify-self: center; margin-top: 6px; }

  @media (max-width: 768px) {
    .list :global(.row) { min-height: 46px; padding: 12px 4px 11px; column-gap: 10px; grid-template-columns: 16px minmax(0, 1fr) auto; }
    /* What it belongs to sits beside the name. A row that is not running takes a second line: why on the left,
       since when on the right, or since when alone. */
    .list :global(.of) { grid-column: 3; text-align: right; max-width: 38vw; }
    .list :global(.when) { grid-column: 3; grid-row: 2; }
    .list :global(.when:last-child) { grid-column: 2 / -1; text-align: left; }
    .list :global(.why) { grid-column: 2; grid-row: 2; }
    .list.solo :global(.why:last-child) { grid-column: 2 / -1; }
    .list :global(.when.inline) { grid-column: 3; grid-row: 1; text-align: right; }
    .list :global(.of ~ .when.inline) { grid-column: 2 / -1; grid-row: 2; text-align: left; }
    .list :global(.of.long) { grid-column: 2 / -1; grid-row: 2; max-width: none; text-align: left; }
    .list :global(.of.long ~ .when), .list :global(.of.long ~ .why) { grid-row: 3; }
  }
</style>
