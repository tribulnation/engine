<!-- What is on its way, in the shape of what will come: `rows` list rows (a mark, a name, a figure) of the height of
     real ones, so nothing shifts when the data lands. It holds its space at once and shows after 300 ms (`.late`), so a
     quick answer never flashes a placeholder: render it as soon as the wait starts. -->
<script lang="ts">
  /** How many rows to stand in for */
  export let rows = 4
  /** What is loading, for screen readers: "Loading tasks" */
  export let label: string
</script>

<div class="sk late" role="status" aria-label={label} aria-busy="true">
  {#each Array(rows) as _, i (i)}
    <div class="sk-row">
      <span class="loading-bar mark"></span>
      <span class="loading-bar name" style="width: {38 + (i * 17) % 30}%"></span>
      <span class="loading-bar fig"></span>
    </div>
  {/each}
</div>

<style>
  .sk { border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); }
  .sk-row { display: flex; align-items: center; gap: 12px; height: 49px; padding: 0 12px; border-bottom: 1px solid var(--border-soft); }
  .sk-row:last-child { border-bottom: 0; }
  .mark { width: 28px; height: 28px; flex: none; }
  .name { height: 12px; }
  .fig { width: 48px; height: 12px; margin-left: auto; }
  @media (max-width: 768px) {
    .sk-row { height: 65px; padding: 0; }
  }
</style>
