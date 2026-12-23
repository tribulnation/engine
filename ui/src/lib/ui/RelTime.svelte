<!-- When something happened, relative ("2 min ago") with the exact time on hover; it keeps itself current. -->
<script lang="ts">
  import { ago } from '$lib/derive'
  import { now } from '$lib/live'
  import { fmtTime } from '$lib/utils'

  /** ISO timestamp; null shows a dash */
  export let at: string | null
</script>

{#if at}
  {@const a = ago(at, Math.max($now, Date.parse(at)))}
  <time class="number" datetime={at} title={fmtTime(at)}>{a.n}<span class="number-unit" class:bare={!a.n}>{a.unit}</span></time>
{:else}
  <span class="faint">–</span>
{/if}

<style>
  .bare { margin-left: 0; }
</style>
