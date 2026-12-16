<!-- Cards with no series fold into one line per reason, so empty metrics don't take a card each. -->
<script lang="ts">
  import type { Card } from '$lib/metricsTables'

  export let cards: Card[]

  $: groups = [...new Set(cards.map(c => c.total.reason ?? 'no data'))]
    .map(reason => ({ reason, names: cards.filter(c => (c.total.reason ?? 'no data') === reason).map(c => c.title) }))
</script>

{#if cards.length}
  <div class="quiet">
    {#each groups as g (g.reason)}
      <div class="q"><span class="k">No data</span><span class="names mono">{g.names.join(', ')}</span><span class="why">{g.reason}</span></div>
    {/each}
  </div>
{/if}

<style>
  .quiet { display: flex; flex-direction: column; gap: var(--s1); }
  .q { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 var(--s2); font-size: var(--fs-sm); color: var(--text-3); }
  .k { font-size: var(--fs-label); font-weight: 700; text-transform: uppercase; letter-spacing: .6px; }
  .names { color: var(--text-2); }
  .why::before { content: '·'; margin-right: var(--s2); }
</style>
