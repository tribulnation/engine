<!-- One stack: its mark and name, one line on it, and the write that puts it right; the other writes are behind
     "⋯"; all of them are off while the page has lost the engine. Then its tasks, its declaration and its history
     as tabs (`?tab=`). Every write shows the engine's plan first; after one made here, what it did shows under the
     name only when it did not go through: one that did is said in a toast, as a task's is. -->
<script lang="ts">
  import { getContext, onDestroy } from 'svelte'
  import { page } from '$app/stores'
  import { stackMark } from '$lib/derive'
  import { offline, tasks } from '$lib/live'
  import { PAGES, editStackHref } from '$lib/routes'
  import { fixAction, quietPause, taskRows } from '$lib/stacks'
  import { loaded, selectedStack, stacks, stacksLoaded, stackWrite } from '$lib/stores'
  import type { StackWriteMode } from '$lib/stores'
  import { queryParam } from '$lib/url'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import Head from '$lib/ui/Head.svelte'
  import Menu from '$lib/ui/Menu.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import Tabs from '$lib/ui/Tabs.svelte'
  import StackDeclaration from '$lib/pages/stacks/StackDeclaration.svelte'
  import StackHistory from '$lib/pages/stacks/StackHistory.svelte'
  import StackTasks from '$lib/pages/stacks/StackTasks.svelte'
  import { lastWrite } from '$lib/pages/stacks/result'

  const TABS = [{ id: 'tasks', label: 'Tasks' }, { id: 'declaration', label: 'Declaration' }, { id: 'history', label: 'History' }]
  const tab = queryParam('tab', 'tasks', ['tasks', 'declaration', 'history'])
  const refresh = getContext<(() => Promise<void>) | undefined>('refresh')
  let retrying = false

  async function retry() {
    retrying = true
    await refresh?.()
    retrying = false
  }

  $: name = $page.params.name ?? ''
  $: selectedStack.set(name || null)
  onDestroy(() => {
    selectedStack.set(null)
    lastWrite.set(null)
  })

  $: s = $stacks.find(x => x.spec.name === name) ?? null
  $: known = new Map($tasks.map(t => [t.key, t]))
  // Status and params from the task feed, which moves on every task change; the stack's own `live` only moves
  // when its drift or status does.
  $: rows = s ? taskRows(s, $loaded ? $tasks : undefined) : []
  $: mark = s ? stackMark(s) : null
  $: tone = mark?.kind === 'fail' ? 'bad' : mark?.kind === 'warn' ? 'warn' : ''
  $: moving = s?.status === 'applying' || s?.status === 'deleting'
  /** The write that puts it right is the page's one button; a stack that is as declared offers its pause there. */
  $: fix = s ? fixAction(s) : null
  $: more = s ? [
    ...(fix && !quietPause(s) ? [{ id: 'pause', label: s.status === 'paused' ? 'Pause again' : 'Pause', disabled: moving || $offline }] : []),
    ...(moving ? [] : [{ id: 'edit', label: 'Edit', href: editStackHref(name) }]),
    { id: 'release', label: s.status === 'paused' ? 'Release, its tasks stay stopped' : 'Release, its tasks keep running', rule: true, disabled: $offline },
    { id: 'remove', label: 'Remove and stop its tasks', danger: true, disabled: $offline },
  ] : []
  $: result = $lastWrite && $lastWrite.name === name && $lastWrite.bad ? $lastWrite : null
  /** The stack the page showed last: a result is about one visit, so it goes when the reader moves on to another stack. */
  let shownFor = ''
  $: if (name !== shownFor) {
    if (shownFor) lastWrite.set(null)
    shownFor = name
  }

  function write(mode: StackWriteMode) {
    stackWrite.set({ mode, name })
  }
</script>

<svelte:head><title>{name} · Stacks · Engine</title></svelte:head>

{#if !s && !$stacksLoaded}
  <Head>{name}</Head>
  <div class="gap">
    {#if $loaded}
      <ErrorState title="Could not load the stack" busy={retrying} on:retry={retry} />
    {:else}
      <Skeleton rows={4} label="Loading the stack" />
    {/if}
  </div>
{:else if !s || !mark}
  <Head bare>
    {name}
    <svelte:fragment slot="meta">No such stack. It may have been removed.</svelte:fragment>
    <svelte:fragment slot="actions"><a class="btn" href={PAGES.stacks}>All stacks</a></svelte:fragment>
  </Head>
{:else}
  <Head {mark}>
    {name}
    <svelte:fragment slot="meta">
      {#each [s.status === 'applied' ? null : mark.label, s.spec.description, s.spec.owner].filter(Boolean) as part, i (i)}
        {#if i > 0}{' '}<span class="sep" aria-hidden="true">·</span>{' '}{/if}<span class={i === 0 && s.status !== 'applied' ? tone : ''}>{part}</span>
      {/each}
    </svelte:fragment>
    <svelte:fragment slot="actions">
      <!-- One button whatever it does: the focus a dialog gives back to it stays on it when a pause turns it into Resume. -->
      <button type="button" class="btn" class:wire={!!fix} disabled={(!fix && moving) || $offline} on:click={() => write(fix ? 'resume' : 'pause')}>{fix === 'resume' ? 'Resume' : fix ? 'Apply again' : 'Pause'}</button>
      <Menu items={more} label="More for {name}" on:select={e => write(e.detail === 'pause' ? 'pause' : e.detail === 'release' ? 'release' : 'remove')} />
    </svelte:fragment>
  </Head>

  {#if result}<p class="result" role="alert">{result.title}. {result.detail}</p>{/if}

  <Tabs tabs={TABS} bind:value={$tab} label="Sections of {name}" />
  <div role="tabpanel" aria-labelledby="tab-{$tab}">
    {#if $tab === 'tasks'}
      <StackTasks {s} {rows} {known} />
    {:else if $tab === 'declaration'}
      <StackDeclaration {s} />
    {:else}
      <StackHistory {name} />
    {/if}
  </div>
{/if}

<style>
  .gap { margin-top: 24px; }
  .result { margin: 12px 0 0 28px; font-size: 13px; line-height: 1.45; color: var(--red-text); overflow-wrap: anywhere; }
</style>
