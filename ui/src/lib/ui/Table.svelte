<!-- A ruled table: hairline rules top and bottom, mono uppercase headers, no zebra, an accent tint on hover.
     On a phone every row becomes a two-line block and the header goes. The page writes the rows in the slot,
     with these classes:

       tr.row            a data row; add `use:rowLink={href}` to open its page on a click anywhere in it
       tr.group          a group heading row: one td holding `.g` with `.gname`, `.gcount` and `.gnote`
       td.c-what         the identity (icon and name, in a `.ident`): first line on a phone. More lines go under the
                         name, inside the same cell: `.sub` (what it is, where it belongs) and `.why` (the reason it
                         needs a look), so the row stays one element that settles, tints and opens as a whole
       td.c-side         the one status or number: right of the identity on a phone
       td.c-full         a cell that takes a whole line of its own on a phone
       td.c-hide         a cell left out on a phone
       td.act            the row's action buttons, right-aligned; a line of their own on a phone
       td.c-menu         the "⋯" menu alone: stays at the right of the first line on a phone
       .r                right-aligned (numbers); put it on the th's column too via `align: 'right'`

     Rows that can change place get `animate:settle` (lib/ui/motion.ts) in a keyed each. -->
<script lang="ts" context="module">
  export type Column = {
    label: string
    /** The label is for screen readers only: the column of a row's buttons or its "⋯" menu */
    hidden?: boolean
    align?: 'right'
    /** A CSS width; with `fixed`, columns keep their place whatever the rows hold */
    width?: string
    /** The unit of a column of figures, after its label as written ("ms"): the cells then hold bare numbers */
    unit?: string
    /** What the column holds, in a sentence, on hover: for a header that is one word */
    hint?: string
  }
</script>

<script lang="ts">
  export let columns: Column[]
  /** What the table lists, for screen readers: "Tasks" */
  export let label: string
  /** Fixed column widths: columns do not move when a filter changes the rows */
  export let fixed = false
</script>

<div class="rt-wrap">
  <table class="rt" class:fixed aria-label={label}>
    <thead>
      <tr>{#each columns as c}<th class:r={c.align === 'right'} style:width={c.width} title={c.hint} scope="col"><span class:sr-only={c.hidden}>{c.label}</span>{#if c.unit}<span class="unit">{c.unit}</span>{/if}</th>{/each}</tr>
    </thead>
    <tbody><slot /></tbody>
  </table>
</div>

<style>
  .rt-wrap { border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }
  .rt { width: 100%; border-collapse: collapse; font-size: 13px; }
  .rt.fixed { table-layout: fixed; }
  th {
    font-family: var(--font-data); font-size: 10px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted-2);
    text-align: left; padding: 9px 12px; border-bottom: 1px solid var(--border); white-space: nowrap;
  }
  .unit { margin-left: 0.5em; font-weight: 400; letter-spacing: 0; text-transform: none; }
  .rt :global(td) { padding: 8px 12px; border-bottom: 1px solid var(--border-soft); vertical-align: middle; }
  .rt :global(tbody tr:last-child td) { border-bottom: 0; }
  .rt :global(tr.row) { transition: background-color var(--t-fast); }
  .rt :global(tr.row:hover) { background: var(--row-hover); }
  .rt :global(tr.row[data-href]) { cursor: pointer; }
  .rt :global(.r) { text-align: right; }
  .rt :global(.ident) { display: flex; align-items: center; gap: 12px; min-width: 0; }
  .rt :global(.ident:has(.sub, .why)) { align-items: flex-start; }
  .rt :global(.ident .sub) { font-size: 12px; color: var(--muted); margin-top: 1px; }
  .rt :global(.ident .why) { font-size: 13px; line-height: 1.45; color: var(--text-soft); margin-top: 4px; overflow-wrap: anywhere; }
  .rt :global(td.act), .rt :global(td.c-menu) { text-align: right; white-space: nowrap; width: 1%; }
  .rt :global(tr.group td) { padding: 18px 12px 7px; border-bottom: 1px solid var(--border); font-size: 12.5px; color: var(--muted); }
  .rt :global(tr.group:first-child td) { padding-top: 12px; }
  .rt :global(tr.group .g) { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .rt :global(tr.group .gname) { font-family: var(--font-data); font-weight: 600; color: var(--text); font-size: 13px; }
  .rt :global(tr.group .gcount) { font-size: 12px; color: var(--muted-2); font-variant-numeric: tabular-nums; }
  .rt :global(tr.group .gnote) { margin-left: auto; font-size: 12px; color: var(--muted-2); }

  @media (max-width: 768px) {
    .rt, .rt :global(tbody), .rt :global(tr), .rt :global(td) { display: block; }
    thead { display: none; }
    .rt :global(td) { padding: 0; border: 0; width: auto !important; }
    .rt :global(tr.row) {
      display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 6px 12px; align-items: center;
      padding: 12px 0; border-bottom: 1px solid var(--border-soft);
    }
    .rt :global(tr.row:has(.c-menu)) { grid-template-columns: minmax(0, 1fr) auto 40px; }
    .rt :global(tbody tr.row:last-child) { border-bottom: 0; }
    .rt :global(td.c-what) { grid-column: 1; }
    .rt :global(td.c-side) { grid-column: 2; grid-row: 1; text-align: right; justify-self: end; }
    .rt :global(td.c-full) { grid-column: 1 / -1; padding-left: 40px; }
    .rt :global(td.act) { width: auto; text-align: left; grid-column: 1 / -1; padding-left: 40px; }
    .rt :global(td.c-menu) { grid-column: 3; grid-row: 1; padding: 0; }
    .rt :global(td.c-hide) { display: none; }
    .rt :global(tr.group td) { padding: 20px 0 8px; }
    .rt :global(tr.group:first-child td) { padding-top: 12px; }
    .rt :global(tr.group .gnote) { margin-left: 0; flex-basis: 100%; padding-left: 22px; }
  }
</style>
