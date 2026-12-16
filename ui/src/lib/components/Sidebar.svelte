<script lang="ts">
  import { onMount } from 'svelte'
  import {
    filteredLiveTasks, filteredHistTasks, taskSearch, selectedKey, selectTask, openModal, loaded,
  } from '$lib/stores'
  import { STATUS_HINT, STOP_REASON_LABEL } from '$lib/status'
  import { relTime, trunc } from '$lib/utils'
  import type { Task } from '$lib/types'

  // Re-render relative times every few seconds.
  let now = Date.now()
  onMount(() => {
    const timer = setInterval(() => { now = Date.now() }, 5000)
    return () => clearInterval(timer)
  })

  /** Details after the status; `_now` makes it re-run on the timer. */
  function details(t: Task, _now: number): string {
    const parts: string[] = []
    if (t.attempt > 1) parts.push(`attempt ${t.attempt}`)
    if (t.status === 'stopped' && t.stop_reason && t.stop_reason !== 'requested') {
      parts.push(STOP_REASON_LABEL[t.stop_reason])
    }
    const when = relTime(t.stopped_at ?? t.started_at)
    if (when) parts.push(when)
    return parts.join(' · ')
  }

  $: sections = [
    { title: 'Live', rows: $filteredLiveTasks, empty: 'No live tasks' },
    { title: 'History', rows: $filteredHistTasks, empty: 'No past tasks' },
  ]
</script>

<aside class="sidebar">
  <div class="search">
    <svg class="search-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
    <input class="fi search-input" type="search" placeholder="Search tasks…" aria-label="Search tasks" bind:value={$taskSearch} />
  </div>

  <div class="body">
    {#if !$loaded}
      <div class="sidebar-note">Loading tasks…</div>
    {:else}
      {#each sections as sec (sec.title)}
        <div class="sec">
          <span class="label">{sec.title}</span>
          <span class="count">{sec.rows.length}</span>
        </div>
        {#each sec.rows as t (t.key)}
          <button
            class="row"
            class:selected={$selectedKey === t.key}
            on:click={() => selectTask(t.key)}
            title={STATUS_HINT[t.status]}
          >
            <span class="dot st-{t.status}"></span>
            <span class="row-body">
              <span class="row-key mono">
                <span class="row-proc">{t.process}/</span>{t.id}
              </span>
              <span class="row-sub">
                <span class="st-{t.status} st-text">{t.status}</span>{#if details(t, now)}{` · ${details(t, now)}`}{/if}
              </span>
              {#if t.status === 'error' && t.error}
                <span class="row-err mono">{trunc(t.error, 60)}</span>
              {/if}
            </span>
          </button>
        {:else}
          <div class="sidebar-note">{$taskSearch ? 'No matching tasks' : sec.empty}</div>
        {/each}
      {/each}
    {/if}
  </div>

  <div class="foot">
    <button class="btn primary new" on:click={() => openModal()}>
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
      Start task
    </button>
  </div>
</aside>

<style>
  .sidebar {
    width: 272px; flex-shrink: 0;
    background: var(--surface); border-right: 1px solid var(--border);
    display: flex; flex-direction: column; min-height: 0;
  }
  .search { position: relative; padding: var(--s3); border-bottom: 1px solid var(--border); }
  .search-icon { position: absolute; left: calc(var(--s3) + 10px); top: 50%; transform: translateY(-50%); color: var(--text-3); pointer-events: none; }
  .search-input { padding-left: 30px; height: 32px; }
  .body { flex: 1; overflow-y: auto; padding-bottom: var(--s2); }
  .sec {
    display: flex; align-items: center; justify-content: space-between;
    padding: var(--s3) var(--s3) var(--s1);
  }
  .sidebar-note { padding: var(--s1) var(--s3) var(--s2); color: var(--text-3); font-size: var(--fs-sm); }

  .row {
    width: 100%; display: flex; align-items: flex-start; gap: var(--s2);
    padding: 7px var(--s3); text-align: left;
    background: transparent; border: none; border-left: 2px solid transparent;
    color: var(--text); cursor: pointer;
  }
  .row:hover { background: var(--surface-2); }
  .row.selected { background: var(--accent-dim); border-left-color: var(--accent-line); }
  .row .dot { margin-top: 5px; }
  .row-body { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  .row-key { font-size: var(--fs-md); font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .row-proc { color: var(--text-3); }
  .row-sub { font-size: var(--fs-sm); color: var(--text-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .row-err { font-size: var(--fs-label); color: var(--red); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

  .foot { border-top: 1px solid var(--border); padding: var(--s3); }
  .new { width: 100%; height: 32px; }

  @media (max-width: 720px) {
    .sidebar { width: 100%; flex: 1; border-right: none; }
  }
</style>
