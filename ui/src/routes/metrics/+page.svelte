<!-- Metrics: the engine's own figures and what is out of band; `?metric=` (with `series=`) is the page of one
     metric, over the span in `?range=`. -->
<script lang="ts">
  import { onDestroy } from 'svelte'
  import { RANGES, metricName } from '$lib/metricsData'
  import { tasks } from '$lib/live'
  import { loadSummary, metricsError, metricsRange, metricsSummary } from '$lib/metricsStore'
  import { upOfMeant } from '$lib/metricsTables'
  import { loaded } from '$lib/stores'
  import MetricDetail from '$lib/pages/metrics/MetricDetail.svelte'
  import MetricsOverview from '$lib/pages/metrics/MetricsOverview.svelte'
  import Empty from '$lib/ui/Empty.svelte'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import Head from '$lib/ui/Head.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { bindParam, queryParam } from '$lib/url'

  const metric = queryParam('metric', '')
  const series = queryParam('series', '')
  onDestroy(bindParam(metricsRange, 'range', 'live', RANGES.map(r => r.id)))

  // Which tasks are meant to run is known once the tasks are in.
  $: sum = $metricsSummary && $loaded ? upOfMeant($metricsSummary, $tasks) : $metricsSummary
  $: decl = $metric && sum ? sum.defs.find(d => d.id === $metric) : undefined
  $: off = sum?.state === 'disabled' || sum?.state === 'unavailable'

  let retrying = false
  async function retry() {
    retrying = true
    await loadSummary()
    retrying = false
  }
</script>

<svelte:head><title>{decl ? `${metricName(decl)} · Metrics` : 'Metrics'} · Engine</title></svelte:head>

{#if $metric && sum && !off}
  <MetricDetail summary={sum} id={$metric} series={$series} bind:range={$metricsRange} />
{:else}
  <Head bare>Metrics</Head>
  {#if !sum && $metricsError}
    <div class="gap"><ErrorState title="Could not load the metrics" message={$metricsError} busy={retrying} on:retry={retry} /></div>
  {:else if sum?.state === 'disabled'}
    <div class="gap"><Empty title="Metrics are switched off" icon="pulse"><span class="mono">enabled = false</span> stands under <span class="mono">[daemon.metrics]</span> in the engine's config.</Empty></div>
  {:else if sum?.state === 'unavailable'}
    <div class="gap"><Empty title="The metrics store is not available" icon="pulse">The engine could not open the file it keeps its figures in. Its log says why.</Empty></div>
  {:else if $metric}
    <div class="gap"><Skeleton rows={5} label="Loading the metric" /></div>
  {:else}
    <MetricsOverview summary={sum} />
  {/if}
{/if}

<style>
  .gap { margin-top: 24px; }
</style>
