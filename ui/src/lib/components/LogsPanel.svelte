<script lang="ts">
  import { afterUpdate } from 'svelte'
  import { get } from 'svelte/store'
  import {
    logs, filteredLogs, logFilter, hiddenLoggers, autoScroll, activeTab,
    selectedKey, olderLogsAvailable, logScope, attempts,
  } from '$lib/stores'
  import { describeError } from '$lib/api'
  import { fmtLogTs, shortSrc } from '$lib/utils'
  import { ALL_LOGS, groupByStart, parseScope, scopeLabel, scopeQuery, scopeValue } from '$lib/logs'
  import * as api from '$lib/api'

  const LEVELS = ['ALL', 'DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']

  let logEl: HTMLElement
  let loggerInput = ''
  let prevCount = 0
  let loadingOlder = false
  let olderError = ''

  // Follow new entries while auto-scroll is on.
  afterUpdate(() => {
    const count = $filteredLogs.length
    if (count !== prevCount && $autoScroll && logEl && $activeTab === 'logs') {
      logEl.scrollTop = logEl.scrollHeight
    }
    prevCount = count
  })

  function hideLogger(name: string) {
    const prefix = name.split('.')[0]
    hiddenLoggers.update(list => list.includes(prefix) ? list : [...list, prefix])
  }

  function addLoggerInput() {
    const v = loggerInput.trim().replace(/,$/, '')
    if (v && !$hiddenLoggers.includes(v)) hiddenLoggers.update(list => [...list, v])
    loggerInput = ''
  }

  function removeHidden(prefix: string) {
    hiddenLoggers.update(list => list.filter(p => p !== prefix))
  }

  function handleLoggerKey(e: KeyboardEvent) {
    if (e.key === 'Enter' || e.key === ',') {
      e.preventDefault()
      addLoggerInput()
    }
  }

  async function loadOlder() {
    const key = get(selectedKey)
    // Live websocket entries have id 0; page from the oldest stored row.
    const oldest = get(logs).find(e => e.id > 0)?.id
    if (!key || oldest === undefined || loadingOlder) return
    loadingOlder = true
    olderError = ''
    const i = key.indexOf('/')
    const scope = get(logScope)
    try {
      const older = await api.fetchTaskLogs(key.slice(0, i), key.slice(i + 1), { before: oldest, ...scopeQuery(scope) })
      if (get(selectedKey) !== key || get(logScope) !== scope) return
      if (older.length) logs.update(items => [...older, ...items])
      else olderLogsAvailable.set(false)
    } catch (e) {
      olderError = describeError(e)
    } finally {
      loadingOlder = false
    }
  }

  function pickScope(e: Event) {
    logScope.set(parseScope((e.currentTarget as HTMLSelectElement).value))
  }

  $: groups = groupByStart($attempts)
  $: scoped = $logScope.start !== null

  function levelLabel(lvl: string): string {
    return lvl === 'WARNING' ? 'WARN' : lvl === 'ALL' ? 'All' : lvl
  }
</script>

<div class="toolbar">
  <select class="fs scope-select" aria-label="Start and attempt" value={scopeValue($logScope)} on:change={pickScope}>
    <option value="all">All logs</option>
    {#each groups as g (g.start)}
      <optgroup label="Start {g.start}">
        <option value={`${g.start}`}>Start {g.start} · all attempts</option>
        {#each g.attempts as a (a.attempt)}
          <option value={`${g.start}.${a.attempt}`}>Start {g.start} · attempt {a.attempt}{a.error ? ' · error' : ''} · {a.log_count} lines</option>
        {/each}
      </optgroup>
    {/each}
  </select>
  <div class="levels" role="group" aria-label="Level">
    {#each LEVELS as lvl (lvl)}
      <button class="lvl l-{lvl.toLowerCase()}" class:on={$logFilter === lvl} on:click={() => logFilter.set(lvl)}>
        {levelLabel(lvl)}
      </button>
    {/each}
  </div>
  <span class="tally">{$filteredLogs.length} / {$logs.length}</span>
  {#if scoped}
    <span class="chip c-blue scope-chip">
      {scopeLabel($logScope)}
      <button class="chip-x" aria-label="Show all logs" on:click={() => logScope.set(ALL_LOGS)}>×</button>
    </span>
  {/if}
  <div class="spacer"></div>
  {#if $olderLogsAvailable && $logs.length}
    <button class="btn small" disabled={loadingOlder} on:click={loadOlder}>
      {loadingOlder ? 'Loading…' : 'Load older'}
    </button>
  {/if}
  <button class="btn small" class:follow={$autoScroll} on:click={() => autoScroll.update(v => !v)} title="Follow new entries">
    <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><polyline points="19 12 12 19 5 12"/></svg>
    {$autoScroll ? 'Following' : 'Follow'}
  </button>
</div>

{#if $hiddenLoggers.length}
  <div class="hidden-row">
    <span class="label">Hidden</span>
    {#each $hiddenLoggers as prefix (prefix)}
      <span class="chip c-red">
        {prefix}
        <button class="chip-x" aria-label="Show {prefix}" on:click={() => removeHidden(prefix)}>×</button>
      </span>
    {/each}
    <input class="fi mono hide-input" bind:value={loggerInput} placeholder="logger prefix…" on:keydown={handleLoggerKey} />
  </div>
{/if}

{#if olderError}
  <div class="older-err"><div class="alert">Could not load older logs: {olderError}</div></div>
{/if}

{#if $filteredLogs.length}
  <div class="log-body" bind:this={logEl}>
    {#each $filteredLogs as e, i (i)}
      <div class="log-row">
        <span class="log-ts">{fmtLogTs(e.ts)}</span>
        <span class="log-lvl {e.level.toLowerCase()}">{e.level}</span>
        <button class="log-src" title="{e.logger}{e.attempt !== null ? ` · attempt ${e.attempt}` : ''} — click to hide" on:click={() => hideLogger(e.logger)}>{shortSrc(e.logger)}</button>
        <span class="log-msg {e.level.toLowerCase()}">{e.msg}</span>
      </div>
    {/each}
  </div>
{:else}
  <div class="empty">
    <div class="empty-title">No log entries</div>
    {#if $logFilter !== 'ALL' || $hiddenLoggers.length || scoped}
      <div class="empty-hint">
        {scoped ? `Showing ${scopeLabel($logScope)} only.` : ''}
        {$logFilter !== 'ALL' ? `Showing ${levelLabel($logFilter)} only.` : ''}
        {$hiddenLoggers.length ? `${$hiddenLoggers.length} logger prefix(es) hidden.` : ''}
      </div>
    {/if}
  </div>
{/if}

<style>
  .toolbar {
    padding: var(--s2) var(--pad-x); border-bottom: 1px solid var(--border);
    display: flex; align-items: center; gap: var(--s2); flex-shrink: 0; flex-wrap: wrap;
    background: var(--surface);
  }
  .levels { display: flex; gap: 2px; flex-wrap: wrap; }
  .lvl {
    height: 24px; padding: 0 var(--s2); background: transparent;
    border: 1px solid transparent; border-radius: var(--r-sm);
    font-size: var(--fs-label); font-weight: 600; cursor: pointer; color: var(--text-3);
    text-transform: uppercase;
  }
  .lvl:hover { border-color: var(--border); color: var(--text-2); }
  .lvl.on { background: var(--surface-2); border-color: var(--border-strong); color: var(--text); }
  .lvl.on.l-info { color: var(--blue); }
  .lvl.on.l-warning { color: var(--yellow); }
  .lvl.on.l-error, .lvl.on.l-critical { color: var(--red); }
  .tally { font-size: var(--fs-sm); color: var(--text-3); }
  .scope-select { display: none; height: 26px; width: auto; max-width: 100%; font-size: var(--fs-sm); }
  .follow { color: var(--green); background: var(--green-dim); border-color: transparent; }

  .hidden-row {
    display: flex; align-items: center; gap: var(--s1) var(--s2); flex-wrap: wrap;
    padding: 6px var(--pad-x); border-bottom: 1px solid var(--border); background: var(--surface);
  }
  .chip-x { background: none; border: none; color: inherit; cursor: pointer; font-size: 12px; line-height: 1; opacity: .7; }
  .chip-x:hover { opacity: 1; }
  .hide-input { width: 150px; height: 24px; }
  .older-err { padding: var(--s2) var(--pad-x) 0; }

  .log-body { flex: 1; overflow-y: auto; padding: var(--s1) 0; }
  .log-row { display: flex; align-items: flex-start; padding: 0 var(--pad-x); min-height: 22px; font-family: var(--mono); font-size: 11px; }
  .log-row:hover { background: var(--surface); }
  .log-ts { width: 74px; flex-shrink: 0; color: var(--text-3); line-height: 22px; }
  .log-lvl { width: 72px; flex-shrink: 0; font-weight: 700; line-height: 22px; color: var(--text-3); }
  .log-src {
    width: 150px; flex-shrink: 0; margin-right: var(--s2); color: var(--text-3); line-height: 22px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-align: left;
    background: none; border: none; padding: 0; cursor: pointer; font: inherit; height: 22px;
  }
  .log-src:hover { color: var(--text-2); text-decoration: line-through; }
  .log-msg { flex: 1; min-width: 0; font-size: 11.5px; color: var(--text); white-space: pre-wrap; word-break: break-word; padding: 3px 0; }
  .log-lvl.info { color: var(--blue); }
  .log-lvl.warning, .log-msg.warning { color: var(--yellow); }
  .log-lvl.error, .log-lvl.critical, .log-msg.error, .log-msg.critical { color: var(--red); }

  @media (max-width: 720px) {
    .scope-select { display: block; flex: 1 1 100%; }
    .scope-chip { display: none; }
    .log-src { display: none; }
    .log-ts { width: 62px; }
    .log-lvl { width: 46px; overflow: hidden; }
  }
</style>
