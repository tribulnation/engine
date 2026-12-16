<!-- The Sim page (only on a manager over the simulated venue): venue controls, faults, venue truth next to beliefs, and live checks. -->
<script lang="ts">
  import { mock } from '$lib/stores'
  import * as api from '$lib/api'
  import {
    disagreeingBeliefs, failingChecks, fmtAt, liveFaults, simChecks, simInfo, simState, simTab,
  } from '$lib/sim'
  import type { SimTab } from '$lib/sim'
  import SimMarkets from './SimMarkets.svelte'
  import SimFaults from './SimFaults.svelte'
  import SimTruth from './SimTruth.svelte'
  import SimChecks from './SimChecks.svelte'

  let busy = false
  let error = ''

  $: paused = $simState?.crowd.paused ?? false
  $: counts = {
    markets: $simState?.markets.length ?? 0,
    faults: $liveFaults,
    truth: $disagreeingBeliefs,
    checks: $failingChecks,
  } satisfies Record<SimTab, number>
  $: tabs = [
    { id: 'markets', label: 'Markets', title: 'Markets on the venue' },
    { id: 'faults', label: 'Faults', title: 'Live fault rules' },
    { id: 'truth', label: 'Truth', title: 'Beliefs that disagree with the venue' },
    { id: 'checks', label: 'Checks', title: 'Failing checks' },
  ] satisfies { id: SimTab, label: string, title: string }[]

  /** Run a control; its error shows in the strip. */
  async function act(f: () => Promise<unknown>) {
    busy = true
    error = ''
    try {
      await f()
    } catch (e) {
      error = api.describeError(e)
    } finally {
      busy = false
    }
  }
</script>

<div class="sim">
  <div class="top">
    <div class="page-hdr">
      <span class="page-title">Simulated venue</span>
      {#if $simInfo}
        <span class="page-sub mono">
          {$simInfo.source}{#if $simInfo.seed !== null} · seed {$simInfo.seed}{/if} · tick {$simInfo.tick} s{#if $simState} · {fmtAt($simState.at)}{/if}
        </span>
      {/if}
    </div>
    {#if $mock}
      <div class="alert warn note">Fixture data (<span class="mono">?mock=1</span>): a mock venue answers the controls, not a manager.</div>
    {/if}

    {#if $simState}
      <div class="strip">
        <button class="btn" disabled={busy} on:click={() => act(() => api.setPaused(!paused))}>
          {paused ? 'Resume crowd' : 'Pause crowd'}
        </button>
        <button class="btn" disabled={busy} on:click={() => act(api.regenerateBooks)} title="Rebuild every crowd book around its mid">Refresh books</button>
        <span class="sep"></span>
        <span class="stat">
          <span class="chip" class:c-yellow={$liveFaults > 0}>{$liveFaults} {$liveFaults === 1 ? 'fault' : 'faults'} live</span>
          {#if $simState.faults.length}
            <button class="btn small ghost" disabled={busy} on:click={() => act(api.clearFaults)}>Clear all</button>
          {/if}
        </span>
        <button class="chip" class:c-red={$failingChecks > 0} class:c-green={$failingChecks === 0 && !!$simChecks} on:click={() => simTab.set('checks')}>
          {$failingChecks} {$failingChecks === 1 ? 'check' : 'checks'} failing
        </button>
      </div>
      {#if paused}
        <div class="alert warn note">Crowd paused: prices frozen, resting orders only fill when you move the price.</div>
      {/if}
      {#if error}<div class="alert note">{error}</div>{/if}
    {/if}
  </div>

  {#if !$simState}
    <div class="empty"><div class="empty-title">Connecting to the simulated venue…</div></div>
  {:else}
    <div class="tabs" role="tablist">
      {#each tabs as t (t.id)}
        <button class="tab" class:on={$simTab === t.id} role="tab" aria-selected={$simTab === t.id} title={t.title} on:click={() => simTab.set(t.id)}>
          {t.label}
          <span class="count" class:bad={t.id !== 'markets' && counts[t.id] > 0} class:warn={t.id === 'faults'}>{counts[t.id]}</span>
        </button>
      {/each}
    </div>

    <div class="page">
      {#if $simTab === 'markets'}
        <SimMarkets />
      {:else if $simTab === 'faults'}
        <SimFaults />
      {:else if $simTab === 'truth'}
        <SimTruth />
      {:else}
        <SimChecks />
      {/if}
    </div>
  {/if}
</div>

<style>
  .sim { flex: 1; display: flex; flex-direction: column; min-height: 0; }
  .top { padding: var(--s5) var(--pad-x) 0; display: flex; flex-direction: column; gap: var(--s2); }
  .top .page-hdr { margin-bottom: 0; }
  .strip { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2); padding-bottom: var(--s2); }
  .sep { width: 1px; height: 18px; background: var(--border); }
  .stat { display: inline-flex; align-items: center; gap: var(--s1); }
  .note { margin-bottom: var(--s1); }

  .tabs {
    border-bottom: 1px solid var(--border); display: flex; align-items: center;
    padding: 0 var(--pad-x); gap: var(--s1); flex-shrink: 0; overflow-x: auto;
  }
  .tab {
    padding: var(--s2) var(--s3); font-size: var(--fs-md); font-weight: 500; color: var(--text-2);
    background: none; border: none; cursor: pointer;
    border-bottom: 2px solid transparent; margin-bottom: -1px;
    display: flex; align-items: center; gap: 6px; white-space: nowrap;
  }
  .tab:hover { color: var(--text); }
  .tab.on { color: var(--text); border-bottom-color: var(--accent-line); }
  .count.bad { color: var(--red); background: var(--red-dim); border-color: transparent; }
  .count.bad.warn { color: var(--yellow); background: var(--yellow-dim); }

  @media (max-width: 720px) {
    .tab { padding: var(--s2); }
    .sep { display: none; }
  }
</style>
