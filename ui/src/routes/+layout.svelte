<!-- What every page shares: the live feeds, the shell around the page, and the two hosts that carry out a write
     from any page (a task's actions, a stack's plan). -->
<script lang="ts">
  import '../app.css'
  import { onMount, onDestroy, setContext } from 'svelte'
  import { get } from 'svelte/store'
  import { afterNavigate, goto } from '$app/navigation'
  import { page } from '$app/stores'
  import Shell from '$lib/shell/Shell.svelte'
  import TaskActions from '$lib/shell/TaskActions.svelte'
  import StackWrite from '$lib/components/StackWrite.svelte'
  import { createMetricsFeed, metricsSummary } from '$lib/metricsStore'
  import { selectedKey, task, logs, attempts, feedStatus, loaded, mock, stacksLoaded, stackWrite } from '$lib/stores'
  import * as api from '$lib/api'
  import { legacyPath, pageOf } from '$lib/routes'
  import { createFeed, lost, pollOnce } from '$lib/ws'
  import { simEnabled } from '$lib/sim'
  import { createSimFeed } from '$lib/simFeed'
  import { holdStill } from '$lib/ui/motion'

  let feed: { destroy(): void } | null = null
  /** The metrics every page reads: live while the Metrics page is open, read again every half minute otherwise */
  let metricsFeed: { setLive(on: boolean): void, destroy(): void } | null = null
  $: metricsFeed?.setLive(pageOf($page.url.pathname) === 'metrics')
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

  // One-shot HTTP refresh after mutations, so the UI reflects a change without
  // waiting for the feed.
  async function refresh() {
    if (get(mock)) return
    try {
      await pollOnce()
    } catch (e) {
      lost(e)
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

  // Nothing moves on first paint: when the tasks, the stacks or the metrics land for the first time (the history says so
  // itself, lib/activity.ts), and when the page changes, the rows they re-sort take their place at once. A row that
  // moves later, by itself, settles.
  $: haveMetrics = $metricsSummary !== null
  $: $loaded, $stacksLoaded, haveMetrics, holdStill()
  afterNavigate(() => holdStill())

  /** An old `/#stacks/<name>` link followed while `/` is open changes only the hash, so `load` (+layout.ts) does not run again. */
  function onHash() {
    const to = $page.url.pathname === '/' ? legacyPath(location.hash) : null
    if (to) void goto(to, { replaceState: true })
  }

  onMount(() => {
    // `?mock=1` shows fixtures instead of a manager (dev server only, loaded only then), on whichever page it opens.
    if (import.meta.env.DEV && new URLSearchParams(location.search).get('mock') === '1') {
      Promise.all([import('$lib/graph.fixture'), import('$lib/sim.fixture'), import('$lib/metrics.fixture')]).then(([g, s, m]) => {
        simFeed = s.startSimMock()
        feed = g.startMock()
        metricsMock = m.startMetricsMock()
      })
    } else {
      feed = createFeed(s => feedStatus.set(s))
      metricsFeed = createMetricsFeed(pageOf(get(page).url.pathname) === 'metrics')
    }
  })

  onDestroy(() => {
    feed?.destroy()
    simFeed?.destroy()
    metricsFeed?.destroy()
    metricsMock?.destroy()
  })
</script>

<svelte:window on:hashchange={onHash} />

<Shell {refresh}>
  <slot />
</Shell>

<TaskActions {refresh} />

{#if $stackWrite}
  {#key $stackWrite}
  <StackWrite mode={$stackWrite.mode} name={$stackWrite.name} />
  {/key}
{/if}
