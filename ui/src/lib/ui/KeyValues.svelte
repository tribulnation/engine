<!-- Names and their values, one pair a line: a task's params and State, a stack's history. Each child is a `<div>`
     holding a `<dt>` and a `<dd>`; `dd.dflt` greys a value that is a default. Long values wrap. -->
<dl class="kv"><slot /></dl>

<style>
  .kv { display: grid; grid-template-columns: fit-content(60%) minmax(0, 1fr); border-top: 1px solid var(--border); font-family: var(--font-data); font-size: 12.5px; line-height: 1.55; }
  .kv > :global(div) { display: grid; grid-template-columns: subgrid; grid-column: 1 / -1; column-gap: 48px; padding: 8px; border-bottom: 1px solid var(--border-soft); }
  .kv :global(dt) { min-width: 150px; color: var(--muted); overflow-wrap: anywhere; }
  .kv :global(dd) { min-width: 0; overflow-wrap: anywhere; white-space: pre-wrap; }
  .kv :global(dd.dflt) { color: var(--muted-2); }
  @media (max-width: 768px) {
    .kv > :global(div) { column-gap: 20px; padding: 10px 4px; }
    .kv :global(dt) { min-width: 0; }
  }
</style>
