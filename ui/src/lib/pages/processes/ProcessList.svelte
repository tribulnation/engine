<!-- What can run here: a process a line, with how many of its tasks are up and how many failed. The rest about a
     process, and starting a task of it, is on its page. `?q=` is the search. -->
<script lang="ts">
  import { countTasks, matches, processMark } from './process'
  import { tasks } from '$lib/live'
  import { processHref } from '$lib/routes'
  import { loaded, processes } from '$lib/stores'
  import Empty from '$lib/ui/Empty.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import SearchField from '$lib/ui/SearchField.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { queryParam } from '$lib/url'

  const q = queryParam('q', '')

  $: sorted = [...$processes].sort((a, b) => a.name.localeCompare(b.name))
  $: shown = sorted.filter(p => matches(p, $q))
</script>

<div class="tools"><SearchField bind:value={$q} main label="Filter processes" /></div>

{#if !$loaded}
  <Skeleton rows={6} label="Loading the processes" />
{:else if $processes.length === 0}
  <Empty title="No process is registered" icon="cube">List them under <span class="mono">processes</span> in engine.toml.</Empty>
{:else if shown.length === 0}
  <Empty title="No process matches “{$q.trim()}”" icon="magnifying-glass">
    <svelte:fragment slot="actions"><button class="btn" type="button" on:click={() => { $q = '' }}>Clear</button></svelte:fragment>
  </Empty>
{:else}
  <List label="Processes" solo>
    {#each shown as p (p.name)}
      {@const c = countTasks($tasks, p.name)}
      <li>
        <a class="row" href={processHref(p.name)}>
          <Mark {...processMark($tasks, p.name)} />
          <span class="name">{p.name}</span>
          {#if c.failed || c.live}
            <span class="when inline">{#if c.failed}<span class="bad">{c.failed} failed</span>{/if}{#if c.failed && c.live}{' · '}{/if}{#if c.live}{c.live} running{/if}</span>
          {/if}
        </a>
      </li>
    {/each}
  </List>
{/if}

<style>
  .tools { display: flex; margin-bottom: 16px; }
  .bad { color: var(--red-text); }
</style>
