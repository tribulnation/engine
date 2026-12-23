<!-- Stacks: the ones that are not as declared first, each with why in one line, then those with a task that keeps
     restarting after errors; the rest are a mark and a name.
     `?q=` holds the search. A stack's writes are on its page. -->
<script lang="ts">
  import { getContext } from 'svelte'
  import Empty from '$lib/ui/Empty.svelte'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import SearchField from '$lib/ui/SearchField.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { stackMark, stackWhy } from '$lib/derive'
  import { newStackHref, stackHref } from '$lib/routes'
  import { filterStacks, quietPause, sortStacks } from '$lib/stacks'
  import { failingKeys } from '$lib/live'
  import { loaded, stacks, stacksLoaded, taskStack } from '$lib/stores'
  import type { StackState } from '$lib/types'
  import { queryParam } from '$lib/url'

  const q = queryParam('q', '')
  const LOOPING = { kind: 'warn' as const, label: 'a task keeps restarting' }
  const refresh = getContext<(() => Promise<void>) | undefined>('refresh')
  let retrying = false

  async function retry() {
    retrying = true
    await refresh?.()
    retrying = false
  }

  // What needs a look first, what is paused on purpose last.
  $: found = sortStacks(filterStacks($stacks, $q))
  /** The tasks that keep restarting after errors, by the stack that declares them */
  $: shaky = [...$failingKeys].reduce<Record<string, string[]>>((all, k) => {
    const name = $taskStack[k]
    return name ? { ...all, [name]: [...(all[name] ?? []), k] } : all
  }, {})
  /** Applied, and a task of it keeps restarting */
  $: loops = (s: StackState) => s.status === 'applied' ? shaky[s.spec.name] : undefined
  $: up = (s: StackState) => s.status === 'applied' && !loops(s)
  $: loud = found.filter(s => !quietPause(s))
  $: shown = [...loud.filter(s => !up(s) && !loops(s)), ...loud.filter(s => loops(s)), ...loud.filter(up), ...found.filter(quietPause)]
</script>

<svelte:head><title>Stacks · Engine</title></svelte:head>

<div class="tools">
  <SearchField bind:value={$q} main label="Filter stacks" />
  <a class="btn wire" href={newStackHref()}>New stack</a>
</div>

{#if !$stacksLoaded && $loaded}
  <!-- The tasks came and the stacks did not: that is a failure to say, not a list still on its way. -->
  <ErrorState title="Could not load the stacks" busy={retrying} on:retry={retry} />
{:else if !$stacksLoaded}
  <Skeleton rows={5} label="Loading stacks" />
{:else if $stacks.length === 0}
  <Empty title="No stacks yet" icon="stack">A stack is a named group of tasks the engine keeps running as declared.</Empty>
{:else if shown.length === 0}
  <Empty title="No stack matches “{$q.trim()}”" icon="magnifying-glass">
    <svelte:fragment slot="actions"><button type="button" class="btn" on:click={() => { $q = '' }}>Clear</button></svelte:fragment>
  </Empty>
{:else}
  <List label="Stacks" solo>
    {#each shown as s (s.spec.name)}
      {@const looping = loops(s)}
      {@const mark = looping ? LOOPING : stackMark(s)}
      {@const why = looping ? `${looping.join(', ')} ${looping.length === 1 ? 'keeps' : 'keep'} restarting after errors` : stackWhy(s)}
      <li>
        <a class="row" class:off={quietPause(s)} href={stackHref(s.spec.name)}>
          <Mark {...mark} />
          <span class="name">{s.spec.name}</span>
          {#if s.status === 'paused' || mark.kind === 'busy'}<span class="when inline">{mark.label}</span>{/if}
          {#if why}<span class="why {mark.kind === 'fail' ? 'bad' : 'warn'}">{why}</span>{/if}
        </a>
      </li>
    {/each}
  </List>
{/if}

<style>
  .tools { display: flex; gap: 12px; margin-bottom: 16px; }
  .tools .btn { flex: none; }
  @media (max-width: 768px) {
    .tools { gap: 8px; }
    .tools .btn { height: 42px; }
  }
</style>
