<script lang="ts">
  import { getContext, setContext } from 'svelte'
  import { get, writable } from 'svelte/store'
  import { FORM_ASSET, formAsset } from '$lib/assets'
  import {
    showModal, modalMode, modalInitProcess, modalInitRunId, modalInitParams,
    processes, selectTask,
  } from '$lib/stores'
  import * as api from '$lib/api'
  import { ApiError, describeError } from '$lib/api'
  import { displayName, foldLabel, formFields, initialValues, fmtRequirement, isSet, issuePath, restartSentence, unfinishedText } from '$lib/utils'
  import type { Process } from '$lib/types'
  import Markdown from '$lib/components/Markdown.svelte'
  import FieldRow from '$lib/components/FieldRow.svelte'

  const refresh = getContext<() => Promise<void>>('refresh')
  const FIX_FIELDS = 'Fix the highlighted fields.'

  let procName = ''
  let runId = ''
  let values: Record<string, unknown> = {}
  // Fields whose number inputs hold text that isn't a number yet, by key.
  let incomplete: Record<string, boolean> = {}
  // Bumped when the form resets, to recreate its inputs (and their in-progress text).
  let epoch = 0
  let formErr = ''
  let missing: string[] = []
  let fieldErrs: Record<string, string> = {}
  let submitting = false
  let copied = false
  /** Optional params left at their defaults when the form opened: behind one expander. */
  let folded = new Set<string>()
  let moreOpen = false

  /** Fold the params that needn't be filled in and are at their defaults; they stay put while edited. */
  function foldDefaults(proc: Process | null | undefined) {
    folded = new Set(formFields(proc).filter(f => !f.required && !isSet(f, values[f.key])).map(f => f.key))
    moreOpen = false
  }

  // Reset from the init stores only when the modal opens, so feed updates to
  // `$processes` don't wipe what the user typed.
  let wasOpen = false
  $: if ($showModal && !wasOpen) {
    wasOpen = true
    procName = $modalInitProcess
    runId = $modalInitRunId
    const proc = get(processes).find(p => p.name === procName) ?? null
    values = { ...initialValues(proc), ...$modalInitParams }
    foldDefaults(proc)
    incomplete = {}
    epoch++
    clearErrors()
    submitting = false
  } else if (!$showModal) {
    wasOpen = false
  }

  $: modify = $modalMode === 'modify'
  $: selected = ($processes.find(p => p.name === procName) ?? null) as Process | null
  $: fields = formFields(selected)
  // The params' asset puts its markets first in the form's market pickers.
  const asset = writable<string | null>(null)
  setContext(FORM_ASSET, asset)
  $: asset.set(formAsset(fields, values))
  // A folded param with an error comes into sight.
  $: if (Object.keys(fieldErrs).some(k => folded.has(k))) folded = new Set([...folded].filter(k => !fieldErrs[k]))
  $: main = fields.filter(f => !folded.has(f.key))
  $: more = fields.filter(f => folded.has(f.key))
  $: moreSet = more.filter(f => isSet(f, values[f.key])).length
  $: if (more.some(f => incomplete[f.key])) moreOpen = true

  function clearErrors() {
    formErr = ''
    missing = []
    fieldErrs = {}
  }

  function pickProcess(name: string) {
    if (name === procName) return
    procName = name
    const proc = $processes.find(p => p.name === procName)
    values = initialValues(proc)
    foldDefaults(proc)
    incomplete = {}
    epoch++
    clearErrors()
  }

  function close() {
    showModal.set(false)
  }

  function setValue(key: string, v: unknown) {
    values[key] = v
    values = values
    if (fieldErrs[key]) {
      delete fieldErrs[key]
      fieldErrs = fieldErrs
      if (Object.keys(fieldErrs).length === 0 && formErr === FIX_FIELDS) formErr = ''
    }
  }

  /** Params to send: empty optional inputs fall back to their defaults. */
  function params(): Record<string, unknown> {
    return Object.fromEntries(Object.entries(values).filter(([, v]) => v !== null && v !== ''))
  }

  function showError(e: unknown) {
    if (e instanceof ApiError && Array.isArray(e.detail)) {
      const byField: Record<string, string> = {}
      const rest: string[] = []
      for (const issue of e.detail) {
        const key = String(issue.loc[0] ?? '')
        const path = issuePath(issue.loc)
        const msg = path ? `${path}: ${issue.msg}` : issue.msg
        if (fields.some(f => f.key === key)) byField[key] = path && byField[key] ? `${byField[key]}; ${msg}` : msg
        else rest.push(issue.msg)
      }
      fieldErrs = byField
      formErr = rest.length ? rest.join('; ') : Object.keys(byField).length ? FIX_FIELDS : e.message
      return
    }
    formErr = describeError(e)
    missing = e instanceof ApiError ? e.missing : []
  }

  async function submit() {
    clearErrors()
    if (!procName) { formErr = 'Select a process.'; return }
    if (!runId.trim()) { formErr = 'Enter a task ID.'; return }
    const unfinished = fields.find(f => incomplete[f.key])
    if (unfinished) {
      fieldErrs = { [unfinished.key]: unfinishedText(unfinished) }
      return
    }
    submitting = true
    const id = runId.trim()
    try {
      if (modify) await api.restartTask(procName, id, params())
      else await api.startTask(procName, id, params())
      close()
      await refresh()
      selectTask(`${procName}/${id}`)
    } catch (e) {
      showError(e)
    } finally {
      submitting = false
    }
  }

  async function copyParams() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(params(), null, 2))
      copied = true
      setTimeout(() => { copied = false }, 1500)
    } catch { /* clipboard unavailable */ }
  }

  function onOverlayClick(e: MouseEvent) {
    if (e.target === e.currentTarget) close()
  }

  function onEnter(e: KeyboardEvent) {
    if (e.key === 'Enter' && !submitting) submit()
  }
</script>

<svelte:window on:keydown={e => e.key === 'Escape' && close()} />

<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-noninteractive-element-interactions -->
<div class="overlay" on:click={onOverlayClick} role="dialog" aria-modal="true" aria-labelledby="modal-title">
  <div class="modal" role="document">
    <div class="modal-hdr">
      <span id="modal-title">{modify ? 'Modify params' : 'Start task'}</span>
      <div class="spacer"></div>
      {#if modify}
        <button class="btn small" class:copied on:click={copyParams} title="Copy params as JSON">{copied ? 'Copied' : 'Copy JSON'}</button>
      {/if}
      <button class="btn ghost icon" on:click={close} aria-label="Close">✕</button>
    </div>

    <div class="modal-body">
      {#if modify}
        <div class="fg">
          <span class="fl">Task</span>
          <div class="mono fixed">{procName}/{runId}</div>
          <div class="fhelp">Restarts the task with these params; it stops first if it's running.</div>
        </div>
      {:else}
        <div class="fg">
          <span class="fl" id="proc-label">Process</span>
          <div class="procs" role="radiogroup" aria-labelledby="proc-label">
            {#each $processes as p (p.name)}
              <button type="button" class="chip pick" class:on={procName === p.name} role="radio" aria-checked={procName === p.name} title={p.name} data-process={p.name} on:click={() => pickProcess(p.name)}>{displayName(p.name)}</button>
            {/each}
          </div>
          {#if $processes.length === 0}
            <div class="fhelp">No processes are registered.</div>
          {/if}
        </div>
      {/if}

      {#if selected}
        <div class="proc-info">
          {#if selected.description}
            <div class="desc"><Markdown content={selected.description} /></div>
          {/if}
          {#if selected.requirements.length}
            <div class="chips">
              {#each selected.requirements as r (r.name)}
                <span class="chip c-purple" title="Requires a {r.process} task">{fmtRequirement(r)}</span>
              {/each}
            </div>
          {/if}
        </div>
      {/if}

      {#if !modify}
        <div class="fg">
          <label class="fl" for="run-id">Task ID <span class="fl-hint">names this task, e.g. btc</span></label>
          <input id="run-id" class="fi mono" bind:value={runId} placeholder="e.g. btc" autocomplete="off" on:keydown={onEnter} />
        </div>
      {/if}

      {#key epoch}
        <div class="params fgrid">
          {#each main as f (f.key)}
            <FieldRow
              class="fg"
              field={f}
              id="field-{f.key}"
              value={values[f.key]}
              issues={fieldErrs[f.key] ? { [f.key]: fieldErrs[f.key] } : {}}
              path={f.key}
              help
              bind:incomplete={incomplete[f.key]}
              on:change={e => setValue(f.key, e.detail)}
              on:keydown={onEnter}
            />
          {/each}
        </div>
        {#if more.length}
          <details class="more" bind:open={moreOpen}>
            <summary>{foldLabel(more.length, moreSet)}</summary>
            <div class="params fgrid">
              {#each more as f (f.key)}
                <FieldRow
                  class="fg"
                  field={f}
                  id="field-{f.key}"
                  value={values[f.key]}
                  path={f.key}
                  help
                  bind:incomplete={incomplete[f.key]}
                  on:change={e => setValue(f.key, e.detail)}
                  on:keydown={onEnter}
                />
              {/each}
            </div>
          </details>
        {/if}
      {/key}

      {#if selected}<div class="fhelp restart">{restartSentence(selected.restart)}</div>{/if}

      {#if formErr}
        <div class="alert">
          {formErr}
          {#if missing.length}
            <div>Start these first:</div>
            <ul class="alert-list">
              {#each missing as m (m)}<li>{m}</li>{/each}
            </ul>
          {/if}
        </div>
      {/if}
    </div>

    <div class="modal-foot">
      <button class="btn" on:click={close}>Cancel</button>
      <button class="btn primary" on:click={submit} disabled={submitting}>
        {#if submitting}{modify ? 'Restarting…' : 'Starting…'}{:else}{modify ? 'Restart' : 'Start'}{/if}
      </button>
    </div>
  </div>
</div>

<style>
  .fixed { font-size: var(--fs-md); padding: 2px 0; }
  .proc-info {
    margin: calc(-1 * var(--s2)) 0 var(--s4); padding-bottom: var(--s3);
    border-bottom: 1px solid var(--border);
    display: flex; flex-direction: column; gap: var(--s2);
  }
  .desc { font-size: var(--fs-sm); color: var(--text-2); line-height: 1.55; }
  .chips { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .chips .chip { white-space: normal; }
  .copied { color: var(--green); }
  .procs { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .restart { margin: 0 0 var(--s3); }
  /* Inputs side by side where they fit, lined up along a row. */
  .params { grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); column-gap: var(--s4); }
  .params > :global(.field.group > .fl-row) { margin-bottom: var(--s1); }
  .more { margin-bottom: var(--s4); }
  .more > summary {
    cursor: pointer; width: fit-content; min-height: 28px; display: flex; align-items: center; gap: var(--s2);
    font-size: var(--fs-sm); color: var(--text-2); list-style: none; margin-bottom: var(--s2);
  }
  .more > summary::-webkit-details-marker { display: none; }
  .more > summary::before {
    content: ''; width: 6px; height: 6px; border-right: 1.5px solid currentColor; border-bottom: 1.5px solid currentColor;
    transform: rotate(-45deg); transition: transform .12s; margin-right: 2px;
  }
  .more[open] > summary::before { transform: rotate(45deg); }
  .more > summary:hover { color: var(--text); }
  @media (max-width: 720px) {
    .more > summary { min-height: 40px; }
    .modal-foot .btn, .modal-hdr .btn { height: 40px; min-width: 40px; }
  }
</style>
