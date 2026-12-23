<!-- The task list, which is also the front page: what failed on top with its error in one line, then what is up as a
     mark and a name, then the stopped ones behind one row. `?q=` holds the search, `?stopped=1` opens the stopped. -->
<script lang="ts">
  import Empty from '$lib/ui/Empty.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import RelTime from '$lib/ui/RelTime.svelte'
  import SearchField from '$lib/ui/SearchField.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { HISTORY_LIMIT } from '$lib/config'
  import { shortReason, taskMark, tries } from '$lib/derive'
  import { failingKeys, now, procs, settled, statusOf, tasks } from '$lib/live'
  import { newTaskHref, taskHref } from '$lib/routes'
  import { histTasks, taskStack } from '$lib/stores'
  import type { Task } from '$lib/types'
  import { queryParam } from '$lib/url'
  import { parts, searchTasks, stopWord } from './list'

  /** A stack's name longer than this goes under its task's name on a phone, instead of into a narrow column beside it */
  const LONG = 18
  const q = queryParam('q', '')
  const stopped = queryParam('stopped', '', ['', '1'] as const)

  $: text = (t: Task) => [t.key, $taskStack[t.key] ?? '', $statusOf(t).word, tries(t, $procs.get(t.process)) ?? ''].join(' ')
  $: list = parts(searchTasks($tasks, $q, text), $failingKeys)
  // A search looks among the stopped ones too.
  $: open = $stopped === '1' || $q.trim() !== ''
  $: rows = [...list.failed, ...list.live]
  $: cut = (key: string) => key.indexOf('/') + 1
</script>

<div class="tools">
  <SearchField bind:value={$q} main label="Filter tasks" />
  <a class="btn wire" href={newTaskHref()}>Start task</a>
</div>

{#if !$settled}
  <Skeleton rows={8} label="Loading tasks" />
{:else if $tasks.length === 0}
  <Empty title="No tasks yet" icon="list-checks" />
{:else if rows.length + list.stopped.length === 0}
  <Empty title="No task matches “{$q.trim()}”" icon="magnifying-glass">
    <svelte:fragment slot="actions"><button type="button" class="btn" on:click={() => { $q = '' }}>Clear</button></svelte:fragment>
  </Empty>
{:else}
  <List label="Tasks">
    {#each rows as t (t.key)}
      {@const mark = taskMark(t, $procs.get(t.process), $now)}
      {@const again = $failingKeys.has(t.key) ? tries(t, $procs.get(t.process)) : null}
      <li>
        <a class="row" href={taskHref(t.key)}>
          <Mark {...mark} />
          <span class="name"><span class="p">{t.key.slice(0, cut(t.key))}</span>{t.key.slice(cut(t.key))}</span>
          {#if $taskStack[t.key]}<span class="of" class:long={$taskStack[t.key].length > LONG}>{$taskStack[t.key]}</span>{/if}
          {#if t.status === 'error'}
            <span class="when"><RelTime at={t.stopped_at} /></span>
            <span class="why bad">{shortReason(t.error) || 'failed'}</span>
          {:else if again}
            <span class="when warn">{again}</span>
            {#if t.error}<span class="why warn">{shortReason(t.error)}</span>{/if}
          {:else if mark.kind !== 'run'}
            <span class="when inline" class:warn={mark.kind === 'warn'}>{mark.label}</span>
          {/if}
        </a>
      </li>
    {/each}
    {#if list.stopped.length && !$q.trim()}
      <li>
        <button type="button" class="row more" aria-expanded={open} on:click={() => { $stopped = open ? '' : '1' }}>
          <svg class="caret" class:open viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>
          <span>{list.stopped.length} stopped</span>
        </button>
      </li>
    {/if}
    {#if open}
      {#each list.stopped as t (t.key)}
        <li>
          <a class="row off" href={taskHref(t.key)}>
            <Mark kind="stop" label="stopped" />
            <span class="name"><span class="p">{t.key.slice(0, cut(t.key))}</span>{t.key.slice(cut(t.key))}</span>
            {#if $taskStack[t.key]}<span class="of" class:long={$taskStack[t.key].length > LONG}>{$taskStack[t.key]}</span>{/if}
            <span class="when">{stopWord($statusOf(t).word)} <RelTime at={t.stopped_at} /></span>
          </a>
        </li>
      {/each}
      {#if $histTasks.length >= HISTORY_LIMIT}<li class="cap">Of the tasks that are down, only the last {HISTORY_LIMIT} are listed.</li>{/if}
    {/if}
  </List>
{/if}

<style>
  .tools { display: flex; gap: 12px; margin-bottom: 16px; }
  .tools .btn { flex: none; }
  .caret { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  .caret.open { transform: rotate(90deg); }
  .cap { padding: 10px 8px; font-size: 12.5px; color: var(--muted); }
  @media (max-width: 768px) {
    .tools { gap: 8px; }
    .tools .btn { height: 42px; }
  }
</style>
