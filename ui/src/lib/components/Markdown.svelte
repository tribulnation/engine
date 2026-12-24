<script lang="ts">
  import { renderMarkdown } from '$lib/markdown';
  export let content: string;
  $: html = renderMarkdown(content);
</script>

<div class="md">{@html html}</div>

<style>
  .md :global(p) { margin: 0 0 6px; }
  .md :global(p:last-child) { margin-bottom: 0; }
  .md :global(code) {
    font-family: var(--font-data);
    font-size: 0.88em;
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 3px;
    padding: 1px 5px;
  }
  .md :global(pre) {
    background: var(--bg);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 8px 10px;
    overflow-x: auto;
    margin: 6px 0;
  }
  .md :global(pre code) {
    background: none;
    border: none;
    padding: 0;
    font-size: 11px;
  }
  .md :global(strong) { font-weight: 600; color: var(--text); }
  .md :global(em) { font-style: italic; }
  .md :global(a) { color: var(--accent); text-decoration: none; }
  .md :global(a:hover) { text-decoration: underline; }
  .md :global(ul), .md :global(ol) { padding-left: 18px; margin: 4px 0; }
  .md :global(li) { margin: 2px 0; }
</style>
