<!-- Processes: what can run here (the list), and what requires what (`?tab=requirements`, the graph). -->
<script lang="ts">
  import GraphView from '$lib/components/GraphView.svelte'
  import ProcessList from '$lib/pages/processes/ProcessList.svelte'
  import Head from '$lib/ui/Head.svelte'
  import Tabs from '$lib/ui/Tabs.svelte'
  import { queryParam } from '$lib/url'

  const TABS = [{ id: 'list', label: 'List' }, { id: 'requirements', label: 'Requirements' }]
  const tab = queryParam('tab', 'list', ['list', 'requirements'])
</script>

<svelte:head><title>{$tab === 'requirements' ? 'Requirements' : 'Processes'} · Engine</title></svelte:head>

<Head bare>Processes</Head>
<Tabs tabs={TABS} bind:value={$tab} label="Processes" />
<div role="tabpanel" aria-labelledby="tab-{$tab}">
  {#if $tab === 'requirements'}<GraphView />{:else}<ProcessList />{/if}
</div>
