<script lang="ts">
  import { onMount, onDestroy, setContext } from 'svelte'
  import { get } from 'svelte/store'
  import Header from '$lib/components/Header.svelte'
  import Sidebar from '$lib/components/Sidebar.svelte'
  import TaskDetail from '$lib/components/TaskDetail.svelte'
  import ProcessesView from '$lib/components/ProcessesView.svelte'
  import GraphView from '$lib/components/GraphView.svelte'
  import ActivityView from '$lib/components/ActivityView.svelte'
  import SimView from '$lib/components/SimView.svelte'
  import StartTaskModal from '$lib/components/StartTaskModal.svelte'
  import StackList from '$lib/components/StackList.svelte'
  import StackDetail from '$lib/components/StackDetail.svelte'
  import StackWrite from '$lib/components/StackWrite.svelte'
  import MetricsView from '$lib/components/metrics/MetricsView.svelte'
  import { createMetricsFeed } from '$lib/metricsStore'
  import {
    view, selectedKey, health, task, logs, attempts, showModal, showRestartMenu, feedStatus, mock,
    selectedStack, stackWrite,
  } from '$lib/stores'
  import type { View } from '$lib/stores'
  import * as api from '$lib/api'
  import { createFeed, pollOnce } from '$lib/ws'
  import { simEnabled } from '$lib/sim'
  import { createSimFeed } from '$lib/simFeed'

  let feed: { destroy(): void } | null = null
  /** The Metrics feed: live while the page is open, a slow refetch for the nav badge otherwise */
  let metricsFeed: { setLive(on: boolean): void, destroy(): void } | null = null
  $: metricsFeed?.setLive($view === 'metrics')
  /** The Metrics fixture's ticker under `?mock=1` */
  let metricsMock: { destroy(): void } | null = null
  /** The sim panel's feed, while the manager is a sim (the fixture's own under `?mock=1`) */
  let simFeed: { destroy(): void } | null = null

  // Follow the capability flag: the sim feed runs only while the manager reports `sim: true`.
  $: if ($simEnabled && !simFeed && !$mock) {
    simFeed = createSimFeed()
  } else if (!$simEnabled && simFeed) {
    simFeed.destroy()
    simFeed = null
  }
  $: if (!$simEnabled && $view === 'sim') view.set('tasks')

  // One-shot HTTP refresh after mutations, so the UI reflects a change without
  // waiting for the feed.
  async function refresh() {
    if (get(mock)) return
    try {
      await pollOnce()
    } catch {
      health.set({ status: 'offline' })
      return
    }
    const key = get(selectedKey)
    if (!key) return
    const i = key.indexOf('/')
    const [proc, id] = [key.slice(0, i), key.slice(i + 1)]
    try {
      const [t, l, a] = await Promise.all([
        api.fetchTask(proc, id),
        api.fetchTaskLogs(proc, id),
        api.fetchTaskAttempts(proc, id),
      ])
      if (get(selectedKey) !== key) return
      task.set(t)
      logs.set(l)
      attempts.set(a)
    } catch {
      // The task may have been deleted; keep what's shown.
    }
  }

  setContext('refresh', refresh)

  // The Stacks page and its open stack live in the URL (`#stacks/<name>`), as does the Metrics
  // page (`#metrics`), so reload and Back keep them. Other views keep the URL bare.
  function hashOf(v: View, stack: string | null): string {
    if (v === 'metrics') return '#metrics'
    return v === 'stacks' ? `#stacks${stack ? `/${encodeURIComponent(stack)}` : ''}` : ''
  }

  function fromHash() {
    const m = location.hash.match(/^#stacks(?:\/(.+))?$/)
    if (m) {
      selectedStack.set(m[1] ? decodeURIComponent(m[1]) : null)
      view.set('stacks')
    } else if (location.hash === '#metrics') {
      view.set('metrics')
    } else if (get(view) === 'stacks' || get(view) === 'metrics') {
      view.set('tasks')
    }
  }

  let routed = false
  $: if (routed && typeof location !== 'undefined') {
    const want = hashOf($view, $selectedStack)
    if (want !== location.hash && (want || location.hash.startsWith('#stacks') || location.hash === '#metrics')) {
      history.pushState(null, '', want || location.pathname + location.search)
    }
  }

  /** The last stack write's outcome, shown on its stack for a few seconds. */
  let flash: { name: string, message: string } | null = null
  let flashTimer: ReturnType<typeof setTimeout> | null = null
  function onWritten(name: string, message: string) {
    flash = { name, message }
    if (flashTimer) clearTimeout(flashTimer)
    flashTimer = setTimeout(() => { flash = null }, 8000)
    refresh()
  }

  function closeMenus() {
    showRestartMenu.set(false)
  }

  onMount(() => {
    fromHash()
    routed = true
    window.addEventListener('popstate', fromHash)
    document.addEventListener('click', closeMenus)
    // `?mock=1` shows the Graph page's fixture instead of a manager (dev server only, loaded only then).
    if (import.meta.env.DEV && new URLSearchParams(location.search).get('mock') === '1') {
      Promise.all([import('$lib/graph.fixture'), import('$lib/sim.fixture'), import('$lib/metrics.fixture')]).then(([g, s, m]) => {
        simFeed = s.startSimMock()
        feed = g.startMock()
        metricsMock = m.startMetricsMock()
        // The Graph fixture opens its page; a `#metrics` URL keeps the Metrics page.
        if (location.hash === '#metrics') view.set('metrics')
      })
    } else {
      feed = createFeed(s => feedStatus.set(s))
      metricsFeed = createMetricsFeed()
      metricsFeed.setLive(get(view) === 'metrics')
    }
  })

  onDestroy(() => {
    feed?.destroy()
    simFeed?.destroy()
    metricsFeed?.destroy()
    metricsMock?.destroy()
    if (typeof document !== 'undefined') document.removeEventListener('click', closeMenus)
    if (typeof window !== 'undefined') window.removeEventListener('popstate', fromHash)
    if (flashTimer) clearTimeout(flashTimer)
  })
</script>

<svelte:window on:keydown={e => { if (e.key === 'Escape') { showModal.set(false); closeMenus() } }} on:hashchange={fromHash} />

<div class="app-root">
  <Header />

  {#if $view === 'tasks'}
    <div class="app-layout tasks" class:has-selection={!!$selectedKey}>
      <Sidebar />
      <main class="main">
        <TaskDetail />
      </main>
    </div>
  {:else if $view === 'stacks'}
    <div class="app-layout stacks" class:has-selection={!!$selectedStack}>
      <StackList />
      <main class="main">
        <StackDetail {flash} />
      </main>
    </div>
  {:else}
    <div class="app-layout">
      <main class="main">
        {#if $view === 'processes'}
          <ProcessesView />
        {:else if $view === 'graph'}
          <GraphView />
        {:else if $view === 'sim'}
          <SimView />
        {:else if $view === 'metrics'}
          <MetricsView />
        {:else}
          <ActivityView />
        {/if}
      </main>
    </div>
  {/if}
</div>

{#if $showModal}
  <StartTaskModal />
{/if}

{#if $stackWrite}
  {#key $stackWrite}
  <StackWrite mode={$stackWrite.mode} name={$stackWrite.name} focus={$stackWrite.focus ?? null} on:done={e => onWritten(e.detail.name, e.detail.message)} />
  {/key}
{/if}

<style>
  .app-root { display: flex; flex-direction: column; height: 100vh; height: 100dvh; overflow: hidden; }

  /* Narrow screens show the task list or the selected task, not both. */
  @media (max-width: 720px) {
    .app-root { padding-bottom: calc(56px + env(safe-area-inset-bottom)); }
    .tasks:not(.has-selection) .main, .stacks:not(.has-selection) .main { display: none; }
    .tasks.has-selection :global(.sidebar), .stacks.has-selection :global(.sidebar) { display: none; }
  }
</style>
