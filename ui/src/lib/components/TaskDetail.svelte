<script lang="ts">
  import { getContext } from 'svelte'
  import { get } from 'svelte/store'
  import {
    task, selectedKey, histTasks, activeTab, logs, attempts, controlFeed, processes,
    showRestartMenu, openModifyModal, selectTask, olderLogsAvailable, view, logScope, seedStates,
    taskStack, selectStack, stacks, stackWrite,
  } from '$lib/stores'
  import type { DetailTab } from '$lib/stores'
  import * as api from '$lib/api'
  import { ApiError, describeError } from '$lib/api'
  import { ALL_LOGS, scopeQuery } from '$lib/logs'
  import type { LogScope } from '$lib/logs'
  import { isLive, isStoppable, STATUS_HINT } from '$lib/status'
  import { fmtRequirement } from '$lib/utils'
  import { detaches } from '$lib/stacks'
  import LogsPanel from './LogsPanel.svelte'
  import AttemptsPanel from './AttemptsPanel.svelte'
  import AttemptRail from './AttemptRail.svelte'
  import TaskMeta from './TaskMeta.svelte'
  import StatePanel from './StatePanel.svelte'
  import ActivityFeed from './ActivityFeed.svelte'

  const refresh = getContext<() => Promise<void>>('refresh')

  // Load attempts and a fresh task whenever the selection changes.
  let loadedKey: string | null = null
  let loadError = ''
  $: if ($selectedKey !== loadedKey) {
    loadedKey = $selectedKey
    actionErrors = {}
    if ($selectedKey) loadDetail($selectedKey)
  }

  function split(key: string): [string, string] {
    const i = key.indexOf('/')
    return [key.slice(0, i), key.slice(i + 1)]
  }

  async function loadDetail(key: string) {
    const [proc, id] = split(key)
    loadError = ''
    try {
      const [t, a] = await Promise.all([
        api.fetchTask(proc, id),
        api.fetchTaskAttempts(proc, id),
      ])
      if (get(selectedKey) !== key) return
      task.set(t)
      seedStates(t)
      attempts.set(a)
    } catch (e) {
      if (get(selectedKey) === key) loadError = describeError(e)
    }
  }

  // Load the newest logs of the selected start or attempt, or of all of them.
  $: if ($selectedKey) loadLogs($selectedKey, $logScope)

  async function loadLogs(key: string, scope: LogScope) {
    const [proc, id] = split(key)
    try {
      const l = await api.fetchTaskLogs(proc, id, scopeQuery(scope))
      if (get(selectedKey) !== key || get(logScope) !== scope) return
      logs.set(l)
      olderLogsAvailable.set(l.length > 0)
    } catch (e) {
      if (get(selectedKey) === key) loadError = describeError(e)
    }
  }

  // Attempts change on every start and restart; refetch them when either number moves.
  let seenAttempt: string | null = null
  $: if ($task && $selectedKey === $task.key) {
    const mark = `${$task.key}#${$task.start}.${$task.attempt}:${$task.status}`
    if (seenAttempt !== null && seenAttempt !== mark) {
      const [proc, id] = split($task.key)
      api.fetchTaskAttempts(proc, id).then(a => {
        if (get(selectedKey) === $task?.key) attempts.set(a)
      }).catch(() => {})
    }
    seenAttempt = mark
  }

  // ── actions ────────────────────────────────────────────────────────────────

  type ActionError = { message: string, missing: string[] }

  // Actions can outlive the selection (a restart waits for the task's shutdown),
  // so their progress and errors are kept per task and only the selected task's show.
  let busyTasks: Record<string, string> = {}
  let actionErrors: Record<string, ActionError> = {}
  $: busy = $selectedKey ? busyTasks[$selectedKey] ?? null : null
  $: actionError = $selectedKey ? actionErrors[$selectedKey] ?? null : null

  function without<T>(record: Record<string, T>, key: string): Record<string, T> {
    const rest = { ...record }
    delete rest[key]
    return rest
  }

  async function act(key: string, name: string, run: () => Promise<unknown>) {
    showRestartMenu.set(false)
    actionErrors = without(actionErrors, key)
    busyTasks = { ...busyTasks, [key]: name }
    try {
      await run()
      await refresh()
    } catch (e) {
      const error = { message: describeError(e), missing: e instanceof ApiError ? e.missing : [] }
      actionErrors = { ...actionErrors, [key]: error }
    } finally {
      busyTasks = without(busyTasks, key)
    }
  }

  function stackOf(key: string) {
    const name = $taskStack[key]
    return name ? $stacks.find(s => s.spec.name === name) ?? null : null
  }

  function params(): Record<string, unknown> {
    return $task?.params ?? {}
  }

  /**
   * Ask before acting by hand on a stack's task in a way that detaches the stack (Stop, Clear
   * logs & restart, Delete; or any start or restart while its stack is paused, live or not):
   * the engine then leaves the stack alone until it is applied again.
   */
  function confirmStop(key: string, question: string, what: 'stop' | 'start' = 'stop'): boolean {
    const owner = stackOf(key)
    if (owner && detaches(owner, what)) {
      const how = what === 'stop' ? 'stopping it' : 'starting it while the stack is paused'
      return confirm(`${question}\n\nIt belongs to stack ${owner.spec.name}: ${how} by hand detaches the stack, so the engine leaves it alone until you apply it again on the Stacks page.`)
    }
    return true
  }

  function stop() {
    if (!$task) return
    if (stackOf($task.key) && !confirmStop($task.key, `Stop ${$task.key}?`)) return
    const [proc, id] = split($task.key)
    act($task.key, 'stop', () => api.stopTask(proc, id))
  }

  function restart() {
    if (!$task) return
    const verb = isLive($task.status) ? 'Restart' : 'Start'
    if (!confirmStop($task.key, `${verb} ${$task.key}?`, 'start')) return
    const [proc, id] = split($task.key)
    act($task.key, 'restart', () => api.restartTask(proc, id, params()))
  }

  function runFresh() {
    if (!$task) return
    const key = $task.key
    const [proc, id] = split(key)
    const taskParams = params()  // now: the selection may change while it stops
    showRestartMenu.set(false)
    const what = stackOf(key)?.status === 'paused' ? 'start' : 'stop'
    if ((what === 'start' || isLive($task.status)) && !confirmStop(key, `Clear the logs of ${key} and restart it?`, what)) return
    act(key, 'restart', async () => {
      await api.stopTask(proc, id).catch(() => {})
      await api.clearTaskLogs(proc, id)
      if (get(selectedKey) === key) {
        logs.set([])
        olderLogsAvailable.set(false)
        attempts.set([])
        logScope.set(ALL_LOGS)
      }
      await api.restartTask(proc, id, taskParams)
    })
  }

  function purge() {
    if (!$task) return
    const key = $task.key
    const [proc, id] = split(key)
    const question = `Delete ${key} with its logs and attempts?`
    showRestartMenu.set(false)
    if (!(isLive($task.status) && stackOf(key) ? confirmStop(key, question) : confirm(question))) return
    act(key, 'purge', async () => {
      await api.purgeTask(proc, id)
      histTasks.update(ts => ts.filter(t => t.key !== key))
      selectTask(null)
    })
  }

  /** New params: a stack's task changes through its stack (with a plan), else restart with them. */
  function modify() {
    showRestartMenu.set(false)
    if (!$task) return
    const owner = stackOf($task.key)
    if (owner) stackWrite.set({ mode: 'edit', name: owner.spec.name, focus: $task.key })
    else openModifyModal($task.process, $task.id, params())
  }

  function toggleMenu(e: MouseEvent) {
    e.stopPropagation()
    showRestartMenu.update(v => !v)
  }

  function showProcess() {
    view.set('processes')
  }

  const TABS: { id: DetailTab, label: string }[] = [
    { id: 'logs', label: 'Logs' },
    { id: 'attempts', label: 'Attempts' },
    { id: 'activity', label: 'Activity' },
  ]

  $: owner = $task ? stackOf($task.key) : null
  /** What stopping this task by hand does to its stack, for the menu hints */
  $: detachesStack = owner && $task && detaches(owner, 'stop') ? `detaches stack ${owner.spec.name}` : ''
  $: live = $task ? isLive($task.status) : false
  $: stoppable = $task ? isStoppable($task.status) : false
  $: proc = $task ? $processes.find(p => p.name === $task?.process) : undefined
  $: taskActions = $task ? $controlFeed.filter(a => a.key === $task?.key || a.actor === $task?.key) : []
  $: tabCounts = {
    logs: $logs.length,
    attempts: $attempts.length,
    activity: taskActions.length,
  } satisfies Record<DetailTab, number>
</script>

{#if !$selectedKey}
  <div class="empty">
    <svg class="empty-icon" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>
    <div class="empty-title">No task selected</div>
    <div class="empty-hint">Pick a task on the left, or start one. The <button class="link" on:click={showProcess}>Processes</button> view lists what can run.</div>
  </div>
{:else}
  <div class="detail">
    <div class="detail-hdr">
      <button class="btn small back" on:click={() => selectTask(null)}>← Tasks</button>
      <div class="title">
        {#if $task}
          <div class="key mono"><span class="proc">{$task.process}/</span>{$task.id}</div>
          {#if proc}
            <div class="sub mono">{proc.module}.{proc.class_name}</div>
          {/if}
          {#if $taskStack[$task.key]}
            <div class="in-stack" title="The stack keeps this task as declared: change its params from the stack; stopping it or changing its params by hand detaches the stack">
              in stack <button class="link mono" on:click={() => selectStack($taskStack[$task?.key ?? ''])}>{$taskStack[$task.key]}</button>
            </div>
          {/if}
        {:else if loadError}
          <div class="key mono">{$selectedKey}</div>
        {:else}
          <div class="key mono muted">loading…</div>
        {/if}
      </div>

      {#if $task}
        <div class="controls">
          <span class="badge st-{$task.status}" title={STATUS_HINT[$task.status]}>
            <span class="dot st-{$task.status}"></span>{$task.status}
          </span>

          {#if stoppable}
            <button class="btn danger" on:click={stop} disabled={busy !== null}>
              {busy === 'stop' ? 'Stopping…' : 'Stop'}
            </button>
          {:else if $task.status === 'stopping'}
            <button class="btn danger" disabled>Stopping…</button>
          {/if}

          <div class="split">
            <button class="btn split-main" on:click={restart} disabled={busy !== null || $task.status === 'stopping'}>
              {busy === 'restart' ? 'Restarting…' : live ? 'Restart' : 'Start again'}
            </button>
            <button class="btn split-caret" on:click={toggleMenu} aria-label="More actions" aria-haspopup="menu" aria-expanded={$showRestartMenu}>▾</button>
            {#if $showRestartMenu}
              <div class="menu" role="menu">
                <button class="menu-item" role="menuitem" on:click={restart}>
                  {live ? 'Restart' : 'Start again'}<span class="menu-hint">same params, keep logs</span>
                </button>
                <button class="menu-item" role="menuitem" on:click={runFresh}>
                  Clear logs &amp; restart<span class="menu-hint">{detachesStack && live ? `drop logs; ${detachesStack}` : 'drop logs and attempts'}</span>
                </button>
                <button class="menu-item" role="menuitem" on:click={modify}>
                  Modify params…<span class="menu-hint">{owner ? `edit stack ${owner.spec.name}, with a plan` : 'restart with new params'}</span>
                </button>
                <hr class="menu-sep" />
                <button class="menu-item danger" role="menuitem" on:click={purge}>
                  Delete{live ? ' (stops it)' : ''}<span class="menu-hint">{detachesStack && live ? `with logs; ${detachesStack}` : 'with logs and attempts'}</span>
                </button>
              </div>
            {/if}
          </div>
        </div>
      {/if}
    </div>

    {#if loadError && !$task}
      <div class="banner"><div class="alert">Could not load {$selectedKey}: {loadError}</div></div>
    {/if}

    {#if actionError}
      <div class="banner">
        <div class="alert">
          {actionError.message}
          {#if actionError.missing.length}
            <div>Start these first:</div>
            <ul class="alert-list">
              {#each actionError.missing as m (m)}<li>{m}</li>{/each}
            </ul>
          {/if}
        </div>
      </div>
    {/if}

    {#if $task}
      <TaskMeta on:modify={modify} />
      {#if live && proc?.states.some(s => s.ui)}
        <StatePanel />
      {/if}

      {#if $task.status === 'waiting' && proc?.requirements.length}
        <div class="banner">
          <div class="alert warn">
            Waiting for its requirements:
            {#each proc.requirements as r, i (r.name)}{i ? ', ' : ' '}<span class="mono">{fmtRequirement(r)}</span>{/each}
          </div>
        </div>
      {/if}

      {#if $task.error}
        <div class="banner">
          <div class="alert">
            <span class="mono err-msg">{$task.error}</span>
            {#if $task.traceback}
              <details class="tb">
                <summary>Traceback</summary>
                <pre class="pre">{$task.traceback.trim()}</pre>
              </details>
            {/if}
          </div>
        </div>
      {/if}
    {/if}

    <div class="tabs" role="tablist">
      {#each TABS as t (t.id)}
        <button class="tab" class:on={$activeTab === t.id} role="tab" aria-selected={$activeTab === t.id} on:click={() => activeTab.set(t.id)}>
          {t.label}
          <span class="count">{tabCounts[t.id]}</span>
        </button>
      {/each}
    </div>

    {#if $activeTab === 'logs'}
      <div class="logs-split">
        <AttemptRail />
        <div class="logs-main"><LogsPanel /></div>
      </div>
    {:else if $activeTab === 'attempts'}
      <AttemptsPanel />
    {:else}
      <div class="tab-scroll">
        <ActivityFeed actions={taskActions} empty="No control actions on this task since the page opened. Past ones are in its logs." />
      </div>
    {/if}
  </div>
{/if}

<style>
  .detail { display: flex; flex-direction: column; flex: 1; min-height: 0; }
  .detail-hdr {
    padding: var(--s3) var(--pad-x); border-bottom: 1px solid var(--border);
    display: flex; align-items: center; gap: var(--s3); flex-shrink: 0; flex-wrap: wrap;
  }
  .back { display: none; }
  .title { flex: 1; min-width: 160px; }
  .key { font-size: var(--fs-xl); font-weight: 600; letter-spacing: -.3px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .key .proc { color: var(--text-3); }
  .sub { font-size: var(--fs-label); color: var(--text-3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .in-stack { font-size: var(--fs-sm); color: var(--text-3); margin-top: 2px; }
  .in-stack .link { color: var(--text-2); }
  .controls { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }

  .split { position: relative; display: flex; }
  .split-main { border-radius: var(--r) 0 0 var(--r); }
  .split-caret { border-radius: 0 var(--r) var(--r) 0; border-left: none; padding: 0 var(--s2); }
  .menu {
    position: absolute; top: calc(100% + 4px); right: 0; z-index: 100;
    background: var(--surface); border: 1px solid var(--border-strong);
    border-radius: var(--r); box-shadow: var(--shadow);
    min-width: 230px; padding: var(--s1) 0;
  }
  .menu-item {
    display: flex; flex-direction: column; align-items: flex-start; gap: 1px;
    width: 100%; text-align: left; padding: 6px var(--s3);
    background: none; border: none; cursor: pointer;
    font-size: var(--fs-md); color: var(--text);
  }
  .menu-item:hover { background: var(--surface-2); }
  .menu-item.danger { color: var(--red); }
  .menu-item.danger:hover { background: var(--red-dim); }
  .menu-hint { font-size: var(--fs-label); color: var(--text-3); }
  .menu-sep { border: none; border-top: 1px solid var(--border); margin: var(--s1) 0; }

  .banner { padding: var(--s2) var(--pad-x) 0; flex-shrink: 0; }
  .err-msg { white-space: pre-wrap; word-break: break-word; }
  .tb { margin-top: var(--s2); }
  .tb summary { cursor: pointer; font-size: var(--fs-sm); font-weight: 600; }
  .tb .pre { margin-top: var(--s2); max-height: 260px; }

  .tabs {
    border-bottom: 1px solid var(--border); display: flex; align-items: center;
    padding: 0 var(--pad-x); gap: var(--s1); flex-shrink: 0; margin-top: var(--s2);
    overflow-x: auto;
  }
  .tab {
    padding: var(--s2) var(--s3); font-size: var(--fs-md); font-weight: 500; color: var(--text-2);
    background: none; border: none; cursor: pointer;
    border-bottom: 2px solid transparent; margin-bottom: -1px;
    display: flex; align-items: center; gap: 6px; white-space: nowrap;
  }
  .tab:hover { color: var(--text); }
  .tab.on { color: var(--text); border-bottom-color: var(--accent-line); }
  .logs-split { flex: 1; display: flex; min-height: 0; }
  .logs-main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
  .tab-scroll { flex: 1; overflow-y: auto; padding: var(--s2) var(--pad-x) var(--s4); display: flex; flex-direction: column; }

  @media (max-width: 720px) {
    .back { display: inline-flex; }
    .key { font-size: var(--fs-lg); }
  }
</style>
