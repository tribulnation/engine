<!-- One task: its mark and name, one line on its state, and the one or two things to do with it; the rest behind
     "⋯" (on a simulator that includes killing it without its shutdown, which asks first as a stop does). What
     writes is off while the page has lost the engine. A failed task, and one that keeps restarting
     after errors, shows its error in full, with the traceback behind a disclosure. Then its log, its params
     and, while it runs, its State. `?tab=` and `?q=` hold the tab and the log's filter. -->
<script lang="ts">
  import { afterUpdate, beforeUpdate, onDestroy } from 'svelte'
  import { get } from 'svelte/store'
  import * as api from '$lib/api'
  import { ApiError, describeError } from '$lib/api'
  import { since, taskMark, tries } from '$lib/derive'
  import { failingKeys, now, offline, procs, settled, statusOf, tasks } from '$lib/live'
  import { simEnabled } from '$lib/sim'
  import { PAGES, newTaskHref, processHref, stackHref, taskHref, withQuery } from '$lib/routes'
  import { isLive, isStoppable } from '$lib/status'
  import { attempts, seedStates, selectedKey, task, taskStack } from '$lib/stores'
  import { act, editHref, failureText, taskBusy, taskFailed } from '$lib/taskActions'
  import type { TaskActionKind } from '$lib/taskActions'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import Head from '$lib/ui/Head.svelte'
  import Icon from '$lib/ui/Icon.svelte'
  import Menu from '$lib/ui/Menu.svelte'
  import RelTime from '$lib/ui/RelTime.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import Tabs from '$lib/ui/Tabs.svelte'
  import { toast } from '$lib/ui/toast'
  import { queryParam } from '$lib/url'
  import LogView from './LogView.svelte'
  import Params from './Params.svelte'
  import States from './States.svelte'
  import { failedAfter } from './task'

  /** The task, `process/id` */
  export let key: string

  const tab = queryParam('tab', 'logs', ['logs', 'params', 'state'])
  const q = queryParam('q', '')

  // ── loading ────────────────────────────────────────────────────────────────

  let loadedKey = ''
  let loadError = ''
  /** The engine has no task of this name */
  let missing = false
  let retrying = false

  $: if (key !== loadedKey) {
    loadedKey = key
    taskFailed.set({})
    void loadDetail(key)
  }

  function split(k: string): [string, string] {
    const i = k.indexOf('/')
    return [k.slice(0, i), k.slice(i + 1)]
  }

  async function loadDetail(k: string) {
    loadError = ''
    missing = false
    void loadAttempts(k)
    try {
      const t = await api.fetchTask(...split(k))
      // The engine still answers for a task it has deleted, as a stopped one: its stored tasks say that it is gone.
      const gone = !isLive(t.status) && await api.fetchTasksHistory().then(all => !all.some(h => h.key === k), () => false)
      if (get(selectedKey) !== k) return
      if (gone) return void (missing = true)
      task.set(t)
      seedStates(t)
    } catch (e) {
      if (get(selectedKey) !== k) return
      if (e instanceof ApiError && e.status === 404) missing = true
      else loadError = describeError(e)
    }
  }

  /** The runs load on their own: without them the log still shows, as one run. */
  async function loadAttempts(k: string) {
    try {
      const a = await api.fetchTaskAttempts(...split(k))
      if (get(selectedKey) === k) attempts.set(a)
    } catch { /* the log groups its lines without the record */ }
  }

  async function retry() {
    retrying = true
    await loadDetail(key)
    retrying = false
  }

  // Shown once the first snapshot is in too: its process and its stack word the page, and would re-lay it a moment later.
  $: t = $task?.key === key && $settled ? $task : null
  // The task's run: its record and its stored log lines (LogView) are read again when it changes.
  $: run = t ? `${t.start}.${t.attempt}:${t.status}` : ''
  let seenRun = ''
  $: if (run && run !== seenRun) {
    if (seenRun) void loadAttempts(key)
    seenRun = run
  }
  $: if (!t) seenRun = ''

  // ── what it is ─────────────────────────────────────────────────────────────

  $: proc = t ? $procs.get(t.process) ?? null : null
  $: stack = $taskStack[key] ?? null
  $: live = t ? isLive(t.status) : false
  $: again = t && $failingKeys.has(key) ? tries(t, proc) : null
  $: needs = t?.status === 'waiting' ? t.targets ?? [] : []
  $: neededBy = live ? $tasks.filter(x => isLive(x.status) && x.targets?.some(g => g.key === key)).map(x => x.key) : []
  $: busy = $taskBusy[key] ?? null
  $: refused = $taskFailed[key] ?? null
  $: uiStates = live ? proc?.states.filter(s => s.ui).map(s => s.name) ?? [] : []
  $: shownTab = $tab === 'state' && !uiStates.length ? 'logs' : $tab

  $: TABS = [{ id: 'logs', label: 'Logs' }, { id: 'params', label: 'Params' }, ...(uiStates.length ? [{ id: 'state', label: 'State' }] : [])]
  $: more = t ? [
    { id: 'edit', label: 'Edit params', href: editHref(key, stack) },
    { id: 'activity', label: 'Activity', href: withQuery(PAGES.activity, { q: key }) },
    { id: 'process', label: `Process ${t.process}`, href: processHref(t.process) },
    // On a simulator: end the task without its shutdown, as a crash would.
    ...(t.status === 'running' && $simEnabled ? [{ id: 'kill', label: 'Kill and restart', rule: true, disabled: $offline }, { id: 'killdown', label: 'Kill, stays down', disabled: $offline }] : []),
    { id: 'fresh', label: live ? 'Clear logs and restart' : 'Clear logs and start', rule: true, disabled: $offline },
    { id: 'delete', label: 'Delete', danger: true, disabled: $offline },
  ] : []

  function pick(id: string) {
    if (id === 'kill' || id === 'killdown' || id === 'fresh' || id === 'delete') act(id, key)
  }

  const REFUSED: Record<TaskActionKind, string> = { restart: 'start', stop: 'stop', fresh: 'clear the logs', delete: 'delete', kill: 'kill', killdown: 'kill' }

  // A task that just started counts its seconds one by one: right after a restart that is the number watched.
  let clock = Date.now()
  let ticking: ReturnType<typeof setInterval> | undefined
  $: young = t?.status === 'running' && !!t.started_at && Math.max($now, clock) - Date.parse(t.started_at) < 60_000
  $: count(young)
  function count(on: boolean) {
    if (on === (ticking !== undefined)) return
    clearInterval(ticking)
    ticking = on ? setInterval(() => { clock = Date.now() }, 1000) : undefined
    if (on) clock = Date.now()
  }
  onDestroy(() => clearInterval(ticking))
  /** The time the uptime is counted to. It stands still while the engine does not answer: the page does not know that the task still runs. */
  let upTo = Date.now()
  $: if (!$offline) upTo = Math.max($now, young ? clock : 0)

  // The buttons change with the task (Stop goes when it is stopped): the focus one of them had stays among them.
  let acts: HTMLElement | undefined
  let inActs = false
  beforeUpdate(() => { inActs = !!acts && acts.contains(document.activeElement) })
  afterUpdate(() => { if (inActs && document.activeElement === document.body) acts?.querySelector<HTMLElement>('button:not(:disabled)')?.focus({ preventScroll: true }) })

  async function copyError() {
    if (!t) return
    try {
      await navigator.clipboard.writeText([t.error, t.traceback].filter(Boolean).join('\n\n'))
      toast('Copied the error')
    } catch {
      toast('The browser did not let the page copy', { tone: 'bad' })
    }
  }
</script>

{#if missing && !t}
  <Head bare>
    <span class="p">{key.slice(0, key.indexOf('/') + 1)}</span>{key.slice(key.indexOf('/') + 1)}
    <svelte:fragment slot="meta">No such task. It may have been deleted.</svelte:fragment>
    <svelte:fragment slot="actions">
      <a class="btn" href={PAGES.tasks}>All tasks</a>
      <a class="btn wire" href={newTaskHref(split(key)[0])}>Start task</a>
    </svelte:fragment>
  </Head>
{:else}
  <Head mark={t ? taskMark(t, proc, $now) : null}>
    <span class="p">{key.slice(0, key.indexOf('/') + 1)}</span>{key.slice(key.indexOf('/') + 1)}
    <svelte:fragment slot="meta">
      {#if t}
        {#if t.status === 'error'}
          <span class="bad">failed</span> {failedAfter(t, proc)}{failedAfter(t, proc) ? ', ' : ''}<RelTime at={t.stopped_at} />
        {:else if t.status === 'stopped'}
          {$statusOf(t).word.toLowerCase()} <RelTime at={t.stopped_at} />
        {:else if t.status === 'running' && t.started_at}
          {@const up = since(t.started_at, Math.max(upTo, Date.parse(t.started_at)))}
          running {up.n} {up.unit}{#if again}, <span class="warn">{again}</span>{/if}
        {:else if t.status === 'waiting'}
          <span class="warn">waiting</span>{#if needs.length}{' for '}{#each needs as n, i (n.key)}{i ? ', ' : ''}<a href={taskHref(n.key)}>{n.key}</a>{/each}{:else}{' for what it requires'}{/if}
        {:else}
          {taskMark(t, proc, $now).label}{#if again}, <span class="warn">{again}</span>{/if}
        {/if}
        {#if stack}{' '}<span class="sep" aria-hidden="true">·</span>{' '}<a href={stackHref(stack)}>{stack}</a>{/if}
        {#if neededBy.length}{' '}<span class="sep" aria-hidden="true">·</span>{' '}required by {#each neededBy as k, i (k)}{i ? ', ' : ''}<a href={taskHref(k)}>{k}</a>{/each}{/if}
      {:else if !loadError}
        <span class="loading-bar wait">Loading</span>
      {/if}
    </svelte:fragment>
    <svelte:fragment slot="actions">
      {#if t}
        <span class="acts" bind:this={acts}>
        {#if live}
          <button type="button" class="btn" aria-busy={busy === 'restart' || busy === 'fresh' || busy === 'kill'} disabled={t.status === 'stopping' || $offline} on:click={() => act('restart', key)}>Restart</button>
          <button type="button" class="btn" aria-busy={busy === 'stop' || busy === 'killdown' || t.status === 'stopping'} disabled={(!isStoppable(t.status) && t.status !== 'stopping') || $offline} on:click={() => act('stop', key)}>Stop</button>
        {:else}
          <button type="button" class="btn wire" aria-busy={busy === 'restart' || busy === 'fresh'} disabled={$offline} on:click={() => act('restart', key)}>Start</button>
        {/if}
        <Menu items={more} label="More for {key}" on:select={e => pick(e.detail)} />
        </span>
      {/if}
    </svelte:fragment>
  </Head>

  {#if refused}
    <p class="refused" role="alert">Could not {refused.kind === 'restart' && live ? 'restart' : REFUSED[refused.kind]}: {failureText(refused)}</p>
  {/if}

  {#if loadError && !t}
    <div class="gap"><ErrorState title="Could not load {key}" message={loadError} busy={retrying} on:retry={retry} /></div>
  {:else if !t}
    <div class="gap"><Skeleton rows={8} label="Loading the task" /></div>
  {:else}
    {#if t.status === 'error' || (again && t.error)}
      <section class="err" aria-label="The error">
        <p class="err-text">{t.error ?? 'It failed without an error message.'}</p>
        <button type="button" class="iconbtn copy" aria-label="Copy the error" title="Copy the error" on:click={copyError}><Icon name="copy" size={15} /></button>
        {#if t.traceback}
          <details>
            <summary><svg class="caret" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>Traceback</summary>
            <pre>{t.traceback.trim()}</pre>
          </details>
        {/if}
      </section>
    {/if}

    <Tabs tabs={TABS} bind:value={$tab} label="Sections of {key}" />
    <div role="tabpanel" aria-labelledby="tab-{shownTab}">
      {#if shownTab === 'logs'}
        <LogView {key} bind:q={$q} {live} mark={run} />
      {:else if shownTab === 'params'}
        <Params task={t} {proc} {stack} />
      {:else}
        <States {key} names={uiStates} />
      {/if}
    </div>
  {/if}
{/if}

<style>
  .wait { display: inline-block; width: 120px; height: 14px; font-size: 0; vertical-align: -2px; }
  .gap { margin-top: 24px; }
  .acts { display: contents; }
  .refused { margin: 12px 0 0 28px; font-size: 13px; line-height: 1.45; color: var(--red-text); overflow-wrap: anywhere; }

  .err {
    position: relative; margin-top: 16px; padding: 12px 48px 12px 14px;
    background: var(--red-soft); border: 1px solid color-mix(in srgb, var(--red) 45%, transparent); border-radius: var(--radius);
  }
  .err-text { font-family: var(--font-data); font-size: 12.5px; line-height: 20px; color: var(--text); white-space: pre-wrap; overflow-wrap: anywhere; }
  .copy { position: absolute; top: 5px; right: 6px; }
  .copy:hover { background: color-mix(in srgb, var(--red) 16%, transparent); }
  details { margin-top: 8px; }
  summary { display: inline-flex; align-items: center; gap: 8px; min-height: 24px; cursor: pointer; list-style: none; font-size: 13px; color: var(--muted); }
  summary::-webkit-details-marker { display: none; }
  summary:hover { color: var(--text); }
  .caret { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  details[open] .caret { transform: rotate(90deg); }
  pre { margin-top: 6px; font-family: var(--font-data); font-size: 12px; line-height: 18px; color: var(--text-soft); white-space: pre-wrap; overflow-wrap: anywhere; }

  @media (max-width: 768px) {
    .err { padding: 14px 52px 14px 14px; }
    .err-text { font-size: 13px; }
    .copy { top: 6px; right: 6px; }
    summary { min-height: 40px; font-size: 14px; }
    pre { font-size: 12.5px; line-height: 19px; }
  }
</style>
