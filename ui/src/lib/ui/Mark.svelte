<!-- The state of a task or a stack as one mark, in a list and beside a page's title: a dot when it runs, a cross when
     it failed, a triangle when it needs a look, a ring when it is stopped, a turning arc while it changes.
     Shape and colour both differ. `label` says it in words for a screen reader and on hover. -->
<script lang="ts" context="module">
  export type MarkKind = 'run' | 'fail' | 'warn' | 'stop' | 'busy'
</script>

<script lang="ts">
  export let kind: MarkKind
  export let label: string
</script>

<svg class="mark {kind}" viewBox="0 0 16 16" width="16" height="16" role="img" aria-label={label}>
  <title>{label}</title>
  {#if kind === 'run'}<circle cx="8" cy="8" r="3.5" />
  {:else if kind === 'fail'}<path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />
  {:else if kind === 'warn'}<path d="M8 3.4l5 8.8H3z" />
  {:else if kind === 'stop'}<circle cx="8" cy="8" r="3.25" />
  {:else}<path d="M8 3.5a4.5 4.5 0 1 1-4.5 4.5" />{/if}
</svg>

<style>
  .mark { flex: none; display: block; }
  .run { fill: var(--green); }
  .fail { fill: none; stroke: var(--red); stroke-width: 2; stroke-linecap: round; }
  .warn { fill: var(--yellow); }
  .stop { fill: none; stroke: var(--muted-2); stroke-width: 1.5; }
  .busy { fill: none; stroke: var(--accent); stroke-width: 1.75; stroke-linecap: round; transform-origin: center; animation: spin var(--t-spin) linear infinite; }
  @media (prefers-reduced-motion: reduce) {
    .busy { animation: none; stroke-dasharray: 3 3; }
  }
</style>
