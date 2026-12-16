<script lang="ts">
  import { getContext, tick } from 'svelte'
  import { health, liveTasks, processes, controlFeed, view, lastRefresh, feedStatus, loaded, stacks, stacksLoaded } from '$lib/stores'
  import { alarm } from '$lib/stacks'
  import type { View } from '$lib/stores'
  import { theme, cycleTheme } from '$lib/theme'
  import { failingChecks, simEnabled } from '$lib/sim'
  import { metricsBad } from '$lib/metricsStore'
  import { base } from '$app/paths'

  const refresh = getContext<() => Promise<void>>('refresh')

  $: healthClass = $health.status === 'ok' ? 'st-online' : $health.status === 'unknown' ? 'st-pending' : 'st-offline'
  $: healthLabel = $health.status === 'ok' ? 'online' : $health.status === 'unknown' ? 'connecting…' : 'offline'

  $: feedClass = $feedStatus === 'connected' ? 'st-online' : $feedStatus === 'polling' ? 'st-stopped' : 'st-pending'
  $: feedLabel = $feedStatus === 'connected' ? 'live' : $feedStatus

  // The nav scrolls sideways at phone width: keep the open view's button in sight.
  const buttons: Partial<Record<View, HTMLButtonElement>> = {}
  $: reveal($view)
  async function reveal(v: View) {
    await tick()
    buttons[v]?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }

  let refreshing = false
  async function doRefresh() {
    refreshing = true
    try { await refresh() } finally { refreshing = false }
  }

  // Icons are 24×24 stroke paths.
  const NAV: { id: View, label: string, icon: string }[] = [
    { id: 'tasks', label: 'Tasks', icon: 'M8 6h13M8 12h13M8 18h13M3.5 6h.01M3.5 12h.01M3.5 18h.01' },
    { id: 'stacks', label: 'Stacks', icon: 'M12 3l9 5-9 5-9-5 9-5zM3 13l9 5 9-5' },
    { id: 'processes', label: 'Processes', icon: 'M4 7l8-4 8 4v10l-8 4-8-4V7zM4 7l8 4 8-4M12 11v10' },
    { id: 'graph', label: 'Graph', icon: 'M6 6m-2.5 0a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0M18 18m-2.5 0a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0M18 6m-2.5 0a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0M8.5 6h7M18 8.5v7' },
    { id: 'sim', label: 'Sim', icon: 'M9 3h6M10 3v6L4.5 19a1.5 1.5 0 0 0 1.3 2h12.4a1.5 1.5 0 0 0 1.3-2L14 9V3' },
    { id: 'activity', label: 'Activity', icon: 'M3 12h4l3-8 4 16 3-8h4' },
    { id: 'metrics', label: 'Metrics', icon: 'M4 20V10M10 20V4M16 20v-7M22 20H2' },
  ]

  // The Sim page exists only on a manager over the simulated venue.
  $: nav = NAV.filter(n => n.id === 'sim' ? $simEnabled : true)

  // The Graph page has no count of its own: it draws the processes and tasks counted beside it.
  // The Sim page counts its failing checks.
  // The Stacks badge counts the stacks that need a look, in red; with none, all stacks, quietly.
  $: stackAlarms = $stacks.filter(alarm).length
  $: counts = {
    tasks: $liveTasks.length,
    stacks: $stacksLoaded ? stackAlarms || $stacks.length : undefined,
    processes: $processes.length,
    sim: $failingChecks,
    activity: $controlFeed.length,
    metrics: $metricsBad || undefined,
  } satisfies Partial<Record<View, number>> as Partial<Record<View, number>>
  // The Metrics badge shows only while series are in their bad band.
  $: bad = { sim: $failingChecks > 0, stacks: stackAlarms > 0, metrics: $metricsBad > 0 } as Partial<Record<View, boolean>>
  $: countTitle = {
    stacks: stackAlarms ? `${stackAlarms} need a look` : 'all as declared',
    metrics: `${$metricsBad} series in the bad band`,
  } as Partial<Record<View, string>>
</script>

<header class="hdr">
  <div class="hdr-logo">
    <!-- Brand mark (tribulnation.com/brand): light ink on dark, dark ink on light. -->
    <img class="mark mark-on-dark" src="{base}/logo-mark-white.svg" alt="" width="24" height="23" />
    <img class="mark mark-on-light" src="{base}/logo-mark-black.svg" alt="" width="24" height="23" />
    <span class="brand">Tribulnation <span class="brand-sub">Engine</span></span>
    {#if $simEnabled}<span class="chip c-yellow sim-chip" title="Simulated venue: no real orders">SIM</span>{/if}
  </div>

  <nav class="nav" aria-label="Views">
    {#each nav as n (n.id)}
      <button class="nav-btn" bind:this={buttons[n.id]} class:on={$view === n.id} aria-current={$view === n.id ? 'page' : undefined} on:click={() => view.set(n.id)}>
        <svg class="nav-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d={n.icon} /></svg>
        <span class="nav-lbl">{n.label}</span>
        {#if $loaded && counts[n.id] !== undefined}<span class="count" class:bad={bad[n.id]} title={countTitle[n.id]}>{counts[n.id]}</span>{/if}
      </button>
    {/each}
  </nav>

  <div class="spacer"></div>

  <div class="hdr-status">
    <span class="hdr-item" title="Manager health">
      <span class="dot {healthClass}"></span>
      <span class="hdr-lbl">{healthLabel}</span>
    </span>
    <span class="hdr-item" title="Feed: {$feedStatus}">
      <span class="dot {feedClass}"></span>
      <span class="hdr-lbl">{feedLabel}</span>
    </span>
    <span class="hdr-ts mono" title="Last update">{$lastRefresh}</span>
  </div>

  <button class="btn ghost icon" on:click={cycleTheme} title="Theme: {$theme}" aria-label="Theme: {$theme}">
    {#if $theme === 'light'}
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
    {:else if $theme === 'dark'}
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>
    {:else}
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>
    {/if}
  </button>
  <button class="btn ghost icon" on:click={doRefresh} disabled={refreshing} title="Refresh" aria-label="Refresh">
    <svg class:spin={refreshing} width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M21 12a9 9 0 1 1-2.6-6.4L21 8"/><path d="M21 3v5h-5"/></svg>
  </button>
</header>

<style>
  .hdr {
    height: 48px; flex-shrink: 0;
    background: var(--surface); border-bottom: 1px solid var(--border);
    display: flex; align-items: center; gap: var(--s3);
    padding: 0 var(--s4);
  }
  .hdr-logo { display: flex; align-items: center; gap: 10px; flex-shrink: 0; }
  .mark { display: block; height: 23px; width: auto; }
  /* Same theme rules as the tokens in app.css: dark by default, light with the OS
     preference unless forced dark, or when forced light. */
  .mark-on-light { display: none; }
  :global(:root[data-theme='light']) .mark-on-light { display: block; }
  :global(:root[data-theme='light']) .mark-on-dark { display: none; }
  @media (prefers-color-scheme: light) {
    :global(:root:not([data-theme='dark'])) .mark-on-light { display: block; }
    :global(:root:not([data-theme='dark'])) .mark-on-dark { display: none; }
  }
  .brand { font-size: 14px; font-weight: 600; letter-spacing: -.01em; white-space: nowrap; }
  .brand-sub { color: var(--text-2); font-weight: 500; }

  .nav { display: flex; gap: 2px; margin-left: var(--s3); min-width: 0; }
  .nav-btn {
    display: flex; align-items: center; gap: 6px;
    height: 30px; padding: 0 var(--s3); border-radius: var(--r);
    background: transparent; border: none; color: var(--text-2);
    font-size: var(--fs-md); font-weight: 500; cursor: pointer; white-space: nowrap;
  }
  .nav-btn:hover { background: var(--surface-2); color: var(--text); }
  .nav-btn.on { background: var(--surface-2); color: var(--text); }
  .count.bad { color: var(--red); background: var(--red-dim); border-color: transparent; }
  .sim-chip { letter-spacing: .5px; }

  .hdr-status { display: flex; align-items: center; gap: var(--s3); }
  .hdr-item { display: flex; align-items: center; gap: 6px; }
  .hdr-lbl { font-size: var(--fs-sm); color: var(--text-2); }
  .hdr-ts { font-size: var(--fs-label); color: var(--text-3); }

  .spin { animation: spin .8s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg) } }

  @media (max-width: 900px) {
    .hdr-ts { display: none; }
  }
  .nav-icon { flex-shrink: 0; opacity: .8; }
  .nav-btn.on .nav-icon { opacity: 1; color: var(--accent-line); }

  /* Phones: the views move to a tab bar at the bottom, icon over label, a count as a corner badge. */
  @media (max-width: 720px) {
    .hdr { padding: 0 var(--s3); gap: var(--s2); }
    .nav {
      position: fixed; left: 0; right: 0; bottom: 0; z-index: 150; margin: 0;
      height: calc(56px + env(safe-area-inset-bottom)); padding: 0 0 env(safe-area-inset-bottom);
      background: var(--surface); border-top: 1px solid var(--border); gap: 0;
    }
    .nav-btn {
      flex: 1; min-width: 0; height: 56px; padding: 6px 0 4px; border-radius: 0;
      flex-direction: column; justify-content: center; gap: 3px; position: relative;
      font-size: var(--fs-label); background: transparent;
    }
    .nav-btn.on { background: transparent; color: var(--text); }
    .nav-btn:hover { background: transparent; }
    .nav-icon { width: 20px; height: 20px; }
    .nav-btn .count { position: absolute; top: 4px; left: calc(50% + 6px); min-width: 16px; padding: 0 4px; line-height: 14px; }
    .sim-chip { padding: 1px 4px; }
    .hdr-lbl { display: none; }
    .hdr-status { gap: var(--s2); }
    .hdr > .btn.icon { width: 40px; height: 40px; }
  }
</style>
