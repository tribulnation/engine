<!-- A catalogue icon, or the label's initial when there is none or it fails to load. -->
<script lang="ts">
  export let src: string | undefined
  export let label: string

  let failed = false
  $: src, (failed = false)
</script>

{#if src && !failed}
  <img class="ci" {src} alt="" loading="lazy" on:error={() => (failed = true)} />
{:else}
  <span class="ci ci-fallback" aria-hidden="true">{label.charAt(0).toUpperCase()}</span>
{/if}

<style>
  .ci { width: 18px; height: 18px; border-radius: 50%; flex-shrink: 0; }
  .ci-fallback {
    display: inline-flex; align-items: center; justify-content: center;
    background: var(--surface-2); border: 1px solid var(--border);
    color: var(--text-2); font-size: 9px; font-weight: 700;
  }
</style>
