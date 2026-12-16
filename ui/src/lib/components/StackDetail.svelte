<!--
  One stack: what isn't as declared and the action that puts it right, then its tasks
  (declared beside running; a class stack's are built from its kind and params, shown above
  them) and its history of applies, pauses, takeovers and removals.
-->
<script lang="ts">
  import { onMount } from 'svelte'
  import {
    stacks, stacksLoaded, selectedStack, selectStack, selectTask, stackWrite, taskStates, liveTasks, histTasks, loaded,
  } from '$lib/stores'
  import type { StackWriteMode } from '$lib/stores'
  import * as api from '$lib/api'
  import { describeError } from '$lib/api'
  import type { AuditEntry, Drift, StackState } from '$lib/types'
  import {
    alarm, driftWord, fixAction, pausedBy, planSummary, quietPause, statusTone, statusWord, taskRows,
  } from '$lib/stacks'
  import type { TaskRow } from '$lib/stacks'
  import { fmtTime, fmtValue, relTime } from '$lib/utils'
  import PlanView from './PlanView.svelte'

  /** The last write's outcome, shown until the next one or another stack */
  export let flash: { name: string, message: string } | null = null

  type Tab = 'tasks' | 'history'
  let tab: Tab = 'tasks'
  let menu = false

  $: s = $stacks.find(x => x.spec.name === $selectedStack) ?? null
  // Status and params from the task feed, which moves on every task change; the stack's own
  // `live` only moves when its drift or status does.
  $: rows = s ? taskRows(s, $loaded ? [...$histTasks, ...$liveTasks] : undefined) : []
  $: fix = s ? fixAction(s) : null
  $: showFlash = flash && s && flash.name === s.spec.name ? flash.message : ''

  // History: loaded when the History tab opens, and again whenever the stack changes.
  let audit: AuditEntry[] | null = null
  let auditError = ''
  let auditFor = ''
  $: if (s && tab === 'history' && auditFor !== `${s.spec.name}@${s.updated_at}`) loadAudit(s)
  $: if ($selectedStack) { menu = false }

  async function loadAudit(st: StackState) {
    const mark = `${st.spec.name}@${st.updated_at}`
    auditFor = mark
    auditError = ''
    if (!audit || audit[0]?.stack !== st.spec.name) audit = null
    try {
      const entries = await api.fetchStackAudit(st.spec.name)
      if (auditFor === mark) audit = entries
    } catch (e) {
      if (auditFor === mark) auditError = describeError(e)
    }
  }

  // A stack opened by URL that the engine doesn't have (any more).
  let missing = ''
  $: missing = $stacksLoaded && $selectedStack && !s ? $selectedStack : ''

  function open(mode: StackWriteMode) {
    menu = false
    if (s) stackWrite.set({ mode, name: s.spec.name })
  }

  const AUDIT_WORD: Record<AuditEntry['action'], string> = {
    apply: 'Applied', resume: 'Resumed', reapply: 'Applied on engine start', pause: 'Paused', delete: 'Removed',
    detach: 'Taken over by hand',
  }

  /** A drift after its task key: the engine's message without the key it starts with, else the kind in words. */
  function driftText(d: Drift): string {
    return d.kind !== 'params' && d.message.startsWith(`${d.key} `) ? d.message.slice(d.key.length + 1) : driftWord(d)
  }

  function liveTone(r: TaskRow): string {
    if (!r.live) return 'st-missing'
    return `st-${r.live.status}`
  }

  /** Declared params, with the running value beside any that differ. */
  function params(r: TaskRow): { key: string, value: string, running: string | null }[] {
    const declared = r.declared ?? r.live?.params ?? {}
    return Object.entries(declared).map(([k, v]) => {
      const run = r.live && r.declared && k in r.live.params && JSON.stringify(r.live.params[k]) !== JSON.stringify(v)
        ? fmtValue(r.live.params[k]) : null
      return { key: k, value: fmtValue(v), running: run }
    })
  }

  /** A task's headline UI State, if it publishes one: e.g. a hedger's position. */
  function stateOf(key: string): string | null {
    const values = $taskStates[key]?.values
    if (!values) return null
    const [name, v] = Object.entries(values)[0] ?? []
    return name && v && !v.truncated && typeof v.value !== 'object' ? `${name} ${fmtValue(v.value)}` : null
  }

  function onDocClick() { menu = false }
  onMount(() => {
    document.addEventListener('click', onDocClick)
    return () => document.removeEventListener('click', onDocClick)
  })
</script>

{#if !$selectedStack}
  <div class="empty">
    {#if flash && !$stacks.some(x => x.spec.name === flash?.name)}<div class="flash" role="status">{flash.message}</div>{/if}
    <svg class="empty-icon" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l9 5-9 5-9-5 9-5z"/><path d="M3 13l9 5 9-5"/></svg>
    <div class="empty-title">{$stacks.some(alarm) ? 'Pick a stack that needs a look' : 'Pick a stack'}</div>
    <div class="empty-hint">A stack keeps a group of tasks as declared. Every change shows the engine's plan before anything runs.</div>
  </div>
{:else if missing}
  <div class="empty">
    <div class="empty-title">No stack named <span class="mono">{missing}</span></div>
    <div class="empty-hint">It was removed, or never existed on this engine. <button class="link" on:click={() => selectStack(null)}>Show all stacks</button></div>
  </div>
{:else if !s}
  <div class="empty"><div class="empty-title">Loading…</div></div>
{:else}
  <div class="detail">
    <header class="d-hdr">
      <button class="btn small back" on:click={() => selectStack(null)}>← Stacks</button>
      <div class="title">
        <h1 class="name mono">{s.spec.name}</h1>
        <div class="meta">
          {#if s.spec.description}<span class="desc">{s.spec.description}</span>{/if}
          <span class="by">
            {#if s.spec.kind}<span class="chip mono" title="A class stack: its tasks are built from its params">{s.spec.kind}</span> {/if}{#if s.spec.owner}<span>{s.spec.owner}</span> · {/if}{#each Object.entries(s.spec.labels) as [k, v] (k)}<span class="chip">{k}: {v}</span> {/each}{#if s.applied_at}<span title={fmtTime(s.applied_at)}>applied {relTime(s.applied_at)}{s.applied_by ? ` by ${s.applied_by}` : ''}</span>{/if}
          </span>
        </div>
      </div>
      <div class="controls">
        {#if !alarm(s) && !quietPause(s)}
          <span class="badge {statusTone(s)}"><span class="dot {statusTone(s)}"></span>{statusWord(s.status)}</span>
        {/if}
        <button class="btn" on:click={() => open('edit')} disabled={s.status === 'applying' || s.status === 'deleting'}>Edit…</button>
        <div class="more">
          <button class="btn icon" aria-label="More actions" aria-haspopup="menu" aria-expanded={menu} on:click|stopPropagation={() => { menu = !menu }}>⋯</button>
          {#if menu}
            <div class="menu" role="menu">
              {#if !quietPause(s)}
                <button class="menu-item" role="menuitem" on:click={() => open('pause')} disabled={s.status === 'applying' || s.status === 'deleting'}>
                  {s.status === 'paused' ? 'Pause again…' : 'Pause…'}<span class="menu-hint">{s.status === 'paused' ? 'stop the tasks of it that run' : 'stop every task of the stack, dependents first'}</span>
                </button>
              {/if}
              <button class="menu-item" role="menuitem" on:click={() => open('release')}>
                Release…<span class="menu-hint">remove the stack, leave its tasks running</span>
              </button>
              <hr class="menu-sep" />
              <button class="menu-item danger" role="menuitem" on:click={() => open('remove')}>
                Remove…<span class="menu-hint">stop its tasks and remove the stack</span>
              </button>
            </div>
          {/if}
        </div>
      </div>
    </header>

    <div class="scroll">
      {#if showFlash}
        <div class="flash" role="status">{showFlash}</div>
      {/if}

      {#if alarm(s) || quietPause(s)}
        <section class="problem" class:quiet={quietPause(s)} class:bad={statusTone(s) === 'st-error'}>
          <div class="p-head">
            <div class="p-why">
              {#if s.status === 'failed'}
                Applying failed: {s.reason}
              {:else if s.status === 'paused'}
                Paused by {pausedBy(s) ?? 'someone'}{s.drift.length ? `: ${s.drift.length} task${s.drift.length === 1 ? '' : 's'} running` : ''}
                <span class="p-sub">Every task of the stack is stopped, and none should run. Resume starts them again as declared.</span>
              {:else if s.status === 'detached'}
                Detached: {s.reason ?? 'a task was taken over by hand'}
                <span class="p-sub">Someone took over a task by hand, so the engine leaves this stack alone. Apply it again to put it back as declared.</span>
              {:else if s.status === 'deleting'}
                Being removed
              {:else}
                {s.drift.length} task{s.drift.length === 1 ? '' : 's'} not as declared
              {/if}
            </div>
            {#if s.status === 'paused' && s.drift.length}
              <button class="btn" on:click={() => open('pause')}>Pause again…</button>
            {/if}
            {#if fix}
              <button class="btn" class:primary={!quietPause(s)} on:click={() => open('resume')}>{fix === 'resume' ? 'Resume…' : 'Apply again…'}</button>
            {/if}
          </div>
          {#if s.drift.length}
            <ul class="drifts">
              {#each s.drift as d (d.key + d.kind)}
                <li class="drift">
                  <span class="d-line">
                    <button class="link mono d-key" on:click={() => selectTask(d.key)}>{d.key}</button>
                    <span class="d-kind">{driftText(d)}</span>
                  </span>
                  {#if Object.keys(d.diff).length}
                    <dl class="d-diff">
                      {#each Object.entries(d.diff) as [field, v] (field)}
                        <dt class="mono">{field}</dt>
                        <dd class="mono">runs <b>{fmtValue(v.before)}</b>, declared <b>{fmtValue(v.after)}</b></dd>
                      {/each}
                    </dl>
                  {/if}
                </li>
              {/each}
            </ul>
          {/if}
        </section>
      {/if}

      {#if s.spec.kind}
        <details class="params">
          <summary>Params of this {s.spec.kind} stack</summary>
          <pre class="mono">{JSON.stringify(s.spec.params ?? {}, null, 2)}</pre>
        </details>
      {/if}

      <div class="tabs" role="tablist">
        <button class="tab" class:on={tab === 'tasks'} role="tab" aria-selected={tab === 'tasks'} on:click={() => { tab = 'tasks' }}>
          Tasks <span class="count">{rows.length}</span>
        </button>
        <button class="tab" class:on={tab === 'history'} role="tab" aria-selected={tab === 'history'} on:click={() => { tab = 'history' }}>
          History
        </button>
      </div>

      {#if tab === 'tasks'}
        {#if rows.length === 0}
          <div class="empty"><div class="empty-title">No tasks declared</div><div class="empty-hint">Edit the stack to add one.</div></div>
        {:else}
          <ul class="tasks">
            {#each rows as r (r.key)}
              {@const state = stateOf(r.key)}
              <li class="task" class:off={r.drift.length > 0}>
                <div class="t-line">
                  <span class="dot {liveTone(r)}"></span>
                  <button class="link mono t-key" on:click={() => selectTask(r.key)}>{r.key}</button>
                  <span class="t-status st-text {liveTone(r)}">{r.live ? r.live.status : 'not running'}</span>
                  {#if state}<span class="t-state mono">{state}</span>{/if}
                  {#if !r.declared}<span class="chip c-yellow">not declared</span>{/if}
                </div>
                {#if params(r).length}
                  <div class="t-params mono">
                    {#each params(r) as p (p.key)}
                      <span class="param" class:differs={p.running !== null}><span class="p-k">{p.key}</span>=<span class="p-v">{p.value}</span>{#if p.running !== null}<span class="p-run"> (runs {p.running})</span>{/if}</span>
                    {/each}
                  </div>
                {/if}
              </li>
            {/each}
          </ul>
        {/if}
      {:else if auditError}
        <div class="alert hist-msg">History didn't load: {auditError} <button class="link" on:click={() => s && loadAudit(s)}>Retry</button></div>
      {:else if audit === null}
        <div class="hist-msg muted">Loading history…</div>
      {:else if audit.length === 0}
        <div class="hist-msg muted">No history yet.</div>
      {:else}
        <ol class="history">
          {#each audit as a, i (`${a.ts}-${i}`)}
            <li class="h-item">
              <div class="h-line">
                <span class="h-ts mono" title={a.ts}>{fmtTime(a.ts)}</span>
                <span class="h-act" class:h-bad={a.result && !a.result.ok}>{AUDIT_WORD[a.action]}{a.result && !a.result.ok ? ', failed' : ''}</span>
                <span class="h-by">by {a.actor}</span>
              </div>
              {#if a.note || a.result?.reason}<div class="h-note">{a.result?.reason ?? a.note}</div>{/if}
              {#if a.plan}
                <details class="h-plan">
                  <summary>{planSummary(a.plan)}</summary>
                  <div class="h-plan-body"><PlanView plan={a.plan} result={a.result} /></div>
                </details>
              {/if}
            </li>
          {/each}
        </ol>
      {/if}
    </div>
  </div>
{/if}

<style>
  .detail { display: flex; flex-direction: column; flex: 1; min-height: 0; }
  .d-hdr {
    padding: var(--s4) var(--pad-x) var(--s3); border-bottom: 1px solid var(--border);
    display: flex; align-items: flex-start; gap: var(--s3); flex-wrap: wrap; flex-shrink: 0;
  }
  .back { display: none; }
  .title { flex: 1; min-width: 200px; display: flex; flex-direction: column; gap: 4px; }
  .name { font-size: var(--fs-xl); font-weight: 600; letter-spacing: -.3px; overflow-wrap: anywhere; line-height: 1.3; }
  .meta { display: flex; flex-direction: column; gap: 2px; }
  .desc { font-size: var(--fs-md); color: var(--text-2); }
  .by { font-size: var(--fs-sm); color: var(--text-3); display: flex; gap: 4px; align-items: center; flex-wrap: wrap; }
  .controls { display: flex; align-items: center; gap: var(--s2); }

  .more { position: relative; }
  .menu {
    position: absolute; top: calc(100% + 4px); right: 0; z-index: 100;
    background: var(--surface); border: 1px solid var(--border-strong);
    border-radius: var(--r); box-shadow: var(--shadow); min-width: 260px; padding: var(--s1) 0;
  }
  .menu-item {
    display: flex; flex-direction: column; align-items: flex-start; gap: 1px; width: 100%; text-align: left;
    padding: 8px var(--s3); background: none; border: none; cursor: pointer; font-size: var(--fs-md); color: var(--text);
  }
  .menu-item:hover:not(:disabled) { background: var(--surface-2); }
  .menu-item:disabled { opacity: .45; cursor: not-allowed; }
  .menu-item.danger { color: var(--red); }
  .menu-item.danger:hover { background: var(--red-dim); }
  .menu-hint { font-size: var(--fs-label); color: var(--text-3); }
  .menu-sep { border: none; border-top: 1px solid var(--border); margin: var(--s1) 0; }

  .scroll { flex: 1; overflow-y: auto; padding: var(--s4) var(--pad-x) var(--s6); }
  .flash {
    margin-bottom: var(--s3); padding: var(--s2) var(--s3); border-radius: var(--r);
    background: var(--green-dim); color: var(--green); font-size: var(--fs-sm); font-weight: 500;
  }

  .problem {
    border: 1px solid color-mix(in srgb, var(--yellow) 40%, transparent); background: var(--yellow-dim);
    border-radius: var(--r); padding: var(--s3) var(--s4); margin-bottom: var(--s4);
    display: flex; flex-direction: column; gap: var(--s3);
  }
  .problem.bad { border-color: color-mix(in srgb, var(--red) 40%, transparent); background: var(--red-dim); }
  .problem.quiet { border-color: var(--border); background: var(--surface-2); }
  .p-head { display: flex; align-items: flex-start; gap: var(--s3); justify-content: space-between; flex-wrap: wrap; }
  .p-why { font-size: var(--fs-lg); font-weight: 600; overflow-wrap: anywhere; display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 200px; }
  .p-sub { font-size: var(--fs-sm); font-weight: 400; color: var(--text-2); }
  .drifts { list-style: none; display: flex; flex-direction: column; gap: var(--s2); }
  .drift { display: flex; flex-direction: column; gap: 2px; }
  .d-line { display: flex; gap: var(--s2); align-items: baseline; flex-wrap: wrap; }
  .d-key { font-size: var(--fs-md); font-weight: 600; color: var(--text); }
  .d-kind { font-size: var(--fs-sm); color: var(--text-2); overflow-wrap: anywhere; }
  .d-msg { font-size: var(--fs-sm); color: var(--text-2); overflow-wrap: anywhere; }
  .d-diff { display: grid; grid-template-columns: max-content 1fr; gap: 2px var(--s3); font-size: var(--fs-sm); color: var(--text-2); }
  .d-diff dt { color: var(--text-3); }
  .d-diff b { color: var(--text); font-weight: 600; font-variant-numeric: tabular-nums; }

  .params { margin-bottom: var(--s3); }
  .params summary { cursor: pointer; font-size: var(--fs-sm); color: var(--text-2); }
  .params pre {
    margin-top: var(--s2); padding: var(--s2) var(--s3); font-size: var(--fs-sm); overflow-x: auto;
    background: var(--bg); border: 1px solid var(--border); border-radius: var(--r);
  }
  .tabs { border-bottom: 1px solid var(--border); display: flex; gap: var(--s1); margin-bottom: var(--s2); }
  .tab {
    padding: var(--s2) var(--s3); font-size: var(--fs-md); font-weight: 500; color: var(--text-2);
    background: none; border: none; cursor: pointer; border-bottom: 2px solid transparent; margin-bottom: -1px;
    display: flex; align-items: center; gap: 6px; min-height: 40px;
  }
  .tab:hover { color: var(--text); }
  .tab.on { color: var(--text); border-bottom-color: var(--accent-line); }

  .tasks { list-style: none; display: flex; flex-direction: column; }
  .task { padding: var(--s3) 0; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 4px; }
  .t-line { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .t-key { font-size: var(--fs-md); font-weight: 600; color: var(--text); overflow-wrap: anywhere; }
  .t-status { font-size: var(--fs-sm); }
  .t-state { margin-left: auto; font-size: var(--fs-sm); color: var(--text-2); font-variant-numeric: tabular-nums; }
  .t-params { font-size: var(--fs-sm); color: var(--text-3); display: flex; flex-wrap: wrap; gap: 2px var(--s3); padding-left: 16px; }
  .p-k { color: var(--text-3); }
  .p-v { color: var(--text-2); }
  .param.differs .p-v { color: var(--text); font-weight: 600; }
  .p-run { color: var(--yellow); margin-left: 4px; }
  :global(.dot.st-missing) { background: transparent; box-shadow: inset 0 0 0 1.5px var(--text-3); }
  :global(.st-missing) { --st: var(--text-3); }

  .hist-msg { margin-top: var(--s3); font-size: var(--fs-sm); }
  .history { list-style: none; display: flex; flex-direction: column; }
  .h-item { padding: var(--s3) 0; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 4px; }
  .h-line { display: flex; gap: var(--s3); align-items: baseline; flex-wrap: wrap; font-size: var(--fs-md); }
  .h-ts { color: var(--text-3); font-size: var(--fs-sm); min-width: 64px; font-variant-numeric: tabular-nums; }
  .h-act { font-weight: 600; }
  .h-act.h-bad { color: var(--red); }
  .h-by { color: var(--text-3); font-size: var(--fs-sm); }
  .h-note { font-size: var(--fs-sm); color: var(--text-2); padding-left: calc(64px + var(--s3)); overflow-wrap: anywhere; }
  .h-plan { padding-left: calc(64px + var(--s3)); }
  .h-plan summary { cursor: pointer; font-size: var(--fs-sm); color: var(--text-2); }
  .h-plan-body { padding: var(--s3) 0 var(--s1); }

  @media (max-width: 720px) {
    .back { display: inline-flex; height: 40px; align-self: flex-start; }
    .p-head .btn { height: 40px; }
    /* Task links get a finger-sized target without changing the line. */
    .t-key, .d-key { padding: 11px 0; margin: -11px 0; }
    .d-hdr { flex-direction: column; align-items: stretch; }
    .controls .btn { height: 40px; }
    .controls .btn.icon { width: 40px; }
    .name { font-size: var(--fs-lg); }
    .t-state { margin-left: 0; }
    .h-note, .h-plan { padding-left: 0; }
  }
</style>
