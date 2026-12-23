<!-- Simulator: did the tasks behave on the simulated venue, and what happens when the venue misbehaves. Only on a
     manager started with `tn engine sim`. The head says the verdict of the checks, and the page opens on them: a
     failing one first. `?tab=` holds the tab, `?market=` the market that is open or filtered on, `?type=` and `?q=`
     the filters of the event log. -->
<script lang="ts">
  import * as api from '$lib/api'
  import SimChecks from '$lib/pages/sim/SimChecks.svelte'
  import SimEvents from '$lib/pages/sim/SimEvents.svelte'
  import SimFaults from '$lib/pages/sim/SimFaults.svelte'
  import SimMarkets from '$lib/pages/sim/SimMarkets.svelte'
  import SimTruth from '$lib/pages/sim/SimTruth.svelte'
  import { verdict } from '$lib/pages/sim/checks'
  import { PAGES, withQuery } from '$lib/routes'
  import { disagreeingBeliefs, liveFaults, patchSim, simChecks, simEnabled, simState } from '$lib/sim'
  import { loaded } from '$lib/stores'
  import Head from '$lib/ui/Head.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import Tabs from '$lib/ui/Tabs.svelte'
  import type { Tab } from '$lib/ui/Tabs.svelte'
  import { toast } from '$lib/ui/toast'
  import { queryParam } from '$lib/url'

  const TAB_IDS = ['checks', 'markets', 'faults', 'truth', 'events'] as const
  const tab = queryParam('tab', 'checks', TAB_IDS)

  /** The head's action that is running */
  let busy = ''
  let error = ''

  $: paused = $simState?.crowd.paused ?? false
  $: v = verdict($simChecks)
  /** A count on a tab only where something is on or wrong. */
  $: tabs = [
    { id: 'checks', label: 'Checks' },
    { id: 'markets', label: 'Markets' },
    { id: 'faults', label: 'Faults', count: $liveFaults || undefined },
    { id: 'truth', label: 'Truth', count: $disagreeingBeliefs || undefined },
    { id: 'events', label: 'Events' },
  ] satisfies Tab[]
  $: mark = !$simChecks ? null
    : v.failing.length ? { kind: 'fail' as const, label: 'checks failing' }
      : v.passing.length ? { kind: 'run' as const, label: 'checks pass' } : { kind: 'busy' as const, label: 'no check has run yet' }

  async function pause() {
    busy = 'pause'
    error = ''
    try {
      const crowd = await api.setPaused(!paused)
      patchSim(s => ({ ...s, crowd }))
    } catch (e) {
      error = `Could not ${paused ? 'resume' : 'pause'} the crowd: ${api.describeError(e)}`
    } finally {
      busy = ''
    }
  }

  async function refreshBooks() {
    busy = 'books'
    error = ''
    try {
      await api.regenerateBooks()
      toast('Every book was rebuilt around its mid')
    } catch (e) {
      error = `Could not rebuild the books: ${api.describeError(e)}`
    } finally {
      busy = ''
    }
  }
</script>

<svelte:head><title>Simulator · Engine</title></svelte:head>

{#if !$simEnabled && $loaded}
  <Head bare>
    Simulator
    <svelte:fragment slot="meta">This engine talks to real venues. The simulator is there on one started with <span class="mono">tn engine sim</span>.</svelte:fragment>
    <svelte:fragment slot="actions"><a class="btn" href={PAGES.tasks}>Tasks</a></svelte:fragment>
  </Head>
{:else}
  <Head {mark}>
    Simulator
    <svelte:fragment slot="meta">
      {#if $simState}
        {#if v.failing.length}<span class="bad">{v.failing.length} {v.failing.length === 1 ? 'check' : 'checks'} failing</span>
        {:else if v.passing.length}{v.passing.length === 1 ? 'the one check passes' : `all ${v.passing.length} checks pass`}
        {:else}no check has run yet{/if}
        {#if paused}<span class="sep" aria-hidden="true">·</span> <span class="warn" title="Prices stand still, and a resting order fills only when you move the price yourself">crowd paused</span>{/if}
        {#if $liveFaults}<span class="sep" aria-hidden="true">·</span> <a href={withQuery(PAGES.sim, { tab: 'faults' })}>{$liveFaults} {$liveFaults === 1 ? 'fault' : 'faults'} live</a>{/if}
        <span class="sep" aria-hidden="true">·</span> <span class="number">t+{Math.floor($simState.at)}<span class="number-unit">s</span></span>
      {/if}
    </svelte:fragment>
    <svelte:fragment slot="actions">
      {#if $simState}
        <button class="btn" aria-busy={busy === 'pause'} on:click={pause}>{paused ? 'Resume crowd' : 'Pause crowd'}</button>
        <button class="btn" aria-busy={busy === 'books'} title="Rebuild every crowd book around its mid" on:click={refreshBooks}>Refresh books</button>
      {/if}
    </svelte:fragment>
  </Head>
  {#if error}<p class="failed" role="alert">{error}</p>{/if}

  {#if !$simState}
    <div class="gap"><Skeleton rows={7} label="Loading the simulated venue" /></div>
  {:else}
    <Tabs {tabs} bind:value={$tab} label="Simulator sections" />
    <div role="tabpanel" aria-labelledby="tab-{$tab}">
      {#if $tab === 'markets'}
        <SimMarkets />
      {:else if $tab === 'faults'}
        <SimFaults />
      {:else if $tab === 'truth'}
        <SimTruth />
      {:else if $tab === 'checks'}
        <SimChecks />
      {:else}
        <SimEvents />
      {/if}
    </div>
  {/if}
{/if}

<style>
  .failed { margin-top: 12px; font-size: 12.5px; color: var(--red-text); overflow-wrap: anywhere; }
  .gap { margin-top: 24px; }
  /* The line under the tabs is the top of what follows. */
  [role='tabpanel'] > :global(.check:first-child), [role='tabpanel'] > :global(.list:first-child) { border-top: 0; margin-top: -16px; }
</style>
