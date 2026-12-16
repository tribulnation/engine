<!--
  Every stack write: edit or create its tasks (or a class stack's params, by its kind's
  form), resume (apply the stored stack again), pause (stop
  every task of it), remove, or release. Each asks the engine for a plan first and
  shows it; confirming sends the plan's token, so the engine applies exactly what was shown or
  answers with the new plan. A new stack of a kind named after its asset (`nameField`, a
  hedge group) takes the asset as its name until a name of its own is typed.
-->
<script lang="ts">
  import { createEventDispatcher, onDestroy, onMount, tick } from 'svelte'
  import { get } from 'svelte/store'
  import { processes, stacks, stackWrite, selectStack } from '$lib/stores'
  import type { StackWriteMode } from '$lib/stores'
  import * as api from '$lib/api'
  import { ApiError, describeError } from '$lib/api'
  import type { ApplyResult, FormField, Plan, PlanResponse, StackKind, StackState } from '$lib/types'
  import {
    actions, blocked, changedFields, desiredTasks, kindIssues, paramErrors, planSummary, specChanges, STACK_NAME,
    statusWord,
  } from '$lib/stacks'
  import { canonical, displayName, formFields, pruneValues, unfinishedText } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import { nameField } from '$lib/assets'
  import KindParams from './KindParams.svelte'
  import PlanView from './PlanView.svelte'
  import StackEditor from './StackEditor.svelte'
  import type { EditRow } from './StackEditor.svelte'

  export let mode: StackWriteMode
  /** The stack written; null for a new one */
  export let name: string | null
  /** A task key to open first in the editor */
  export let focus: string | null = null

  const dispatch = createEventDispatcher<{ done: { name: string, message: string } }>()

  type Phase = 'edit' | 'plan' | 'applying' | 'result'

  /** The stack as it was when the dialog opened (or was started again from): the edit sends its labels. */
  let stack: StackState | null = name ? get(stacks).find(s => s.spec.name === name) ?? null : null

  let phase: Phase = mode === 'create' || mode === 'edit' ? 'edit' : 'plan'
  let plan: Plan | null = null
  let result: ApplyResult | null = null
  let planning = false
  let error = ''
  /** Why the shown plan replaced the one confirmed (409) */
  let notice = ''
  /** The plan a 409 replaced, to mark what is new */
  let previous: Plan | null = null
  let incomplete: Record<string, boolean> = {}
  let elapsed = 0
  let timer: ReturnType<typeof setInterval> | null = null

  // The editor's state, from the declared tasks (or empty for a new stack).
  let newName = ''
  let owner = ''
  let description = ''
  let rows: EditRow[] = []
  /** The stack's kind; null for a plain stack (its tasks) */
  let kind: string | null = null
  /** A class stack's params as edited: what was stored, or nothing for a new one */
  let params: Record<string, unknown> = {}
  /** Bumped when the kind or its params are set from outside, to recreate the inputs */
  let kindEpoch = 0
  seed(stack)

  /** The registered kinds; null until loaded, or empty on an engine without them */
  let kinds: StackKind[] | null = null
  let kindIncomplete: Record<string, boolean> = {}
  $: kindDef = kind ? kinds?.find(k => k.kind === kind) ?? null : null
  $: kindFields = formFields(kindDef)
  /** The field a new stack of the kind is named after; null for none */
  $: nameFrom = mode === 'create' && kindDef ? nameField(kindFields) : null
  $: nameSource = nameFrom && typeof params[nameFrom.key] === 'string' ? (params[nameFrom.key] as string).trim() : ''
  /** The name last filled in from the field: the name follows the field while it still reads this */
  let filledName = ''
  $: follow(nameSource)
  function follow(source: string) {
    if (newName.trim() === filledName) newName = filledName = source
  }
  /** Set when the stack changed elsewhere since it was seeded: applying would overwrite that */
  let stale: { changes: string[], fresh: StackState | null } | null = null

  function seed(s: StackState | null) {
    kind = s?.spec.kind ?? null
    params = { ...(s?.spec.params ?? {}) }
    kindEpoch++
    owner = s?.spec.owner ?? ''
    description = s?.spec.description ?? ''
    rows = (s?.spec.tasks ?? []).map(t => ({
      process: t.process, id: t.id, values: { ...t.params }, declared: t.params, removed: false, epoch: 0,
    }))
  }

  /**
   * Whether the stored stack is still the one the edit started from. The plan's token covers
   * only the steps, so a change elsewhere to labels, owner, description or a stopped task's
   * params would be overwritten without a 409: catch it here instead.
   */
  async function fresh(): Promise<boolean> {
    if (mode !== 'edit' && mode !== 'create') return true
    let now: StackState | null
    try {
      now = await api.fetchStack(target)
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e
      now = null
    }
    const changes = mode === 'create'
      ? (now ? ['created'] : [])
      : now ? (stack ? specChanges(stack.spec, now.spec) : []) : ['removed']
    stale = changes.length ? { changes, fresh: now } : null
    return !stale
  }

  // The alert sits above the form: bring it into view, the form may be scrolled far down.
  let staleEl: HTMLElement | null = null
  $: if (stale) tick().then(() => staleEl?.scrollIntoView?.({ block: 'nearest' }))

  /** Start the edit again from the stack as stored now, dropping what was typed. */
  function startOver() {
    if (mode === 'edit' && stale?.fresh) {
      stack = stale.fresh
      seed(stack)
    }
    stale = null
    plan = null
    previous = null
    notice = ''
    error = ''
    phase = 'edit'
  }

  $: target = name ?? newName.trim()
  /** A resume of a pause (rather than applying again after drift, a failure or a takeover) */
  $: resuming = stack?.status === 'paused'
  $: live = $stacks.find(s => s.spec.name === target) ?? null
  $: isBlocked = !!plan && blocked(plan)
  /** Fields left holding unfinished text, by task key and field: flagged before asking for a plan. */
  let unfinished: Record<string, Record<string, string>> = {}
  $: errors = mergeErrors(paramErrors(plan), unfinished)
  /** Params left holding unfinished text, by field: flagged before asking for a plan. */
  let kindUnfinished: Issues = {}
  $: planKindIssues = kindIssues(plan)
  $: kindErrors = { ...planKindIssues, ...kindUnfinished }

  /** Pick plain tasks or a kind for a new stack: its form starts empty. */
  function pickKind(k: string | null) {
    if (k === kind) return
    kind = k
    params = {}
    // The task editor's inputs go with it: their unfinished text is gone when it comes back.
    incomplete = {}
    kindIncomplete = {}
    kindUnfinished = {}
    kindEpoch++
  }

  /** The params to send: only what differs from the defaults; as stored for a kind this engine lacks. */
  function sentParams(): Record<string, unknown> {
    return kindDef ? pruneValues(params, kindFields) : params
  }
  function mergeErrors(a: Record<string, Record<string, string>>, b: Record<string, Record<string, string>>) {
    const out = { ...a }
    for (const [k, v] of Object.entries(b)) out[k] = { ...out[k], ...v }
    return out
  }

  $: title = titleOf(mode, phase)
  function titleOf(m: StackWriteMode, p: Phase): string {
    const n = name ?? (newName.trim() || 'new stack')
    switch (m) {
      case 'create': return p === 'edit' ? 'New stack' : `Create ${n}`
      case 'edit': return p === 'edit' ? `Edit ${n}` : `Apply changes to ${n}`
      case 'resume': return resuming ? `Resume ${n}` : `Apply ${n} again`
      case 'remove': return `Remove ${n}`
      case 'release': return `Release ${n}`
      case 'pause': return `Pause ${n}`
    }
  }

  $: confirmLabel = labelOf(mode, plan)
  function labelOf(m: StackWriteMode, p: Plan | null): string {
    const changes = p ? actions(p).length : 0
    switch (m) {
      case 'create': return 'Create stack'
      case 'edit': return changes ? 'Apply changes' : 'Save'
      case 'resume': return resuming ? 'Resume stack' : 'Apply again'
      case 'remove': return changes ? `Stop ${changes} task${changes === 1 ? '' : 's'} and remove` : 'Remove stack'
      case 'release': return 'Release and remove'
      case 'pause': return changes ? `Stop ${changes} task${changes === 1 ? '' : 's'} and pause` : 'Pause stack'
    }
  }

  /** What confirming does beyond the steps, said once under them. */
  $: consequence = consequenceOf(mode, plan)
  function consequenceOf(m: StackWriteMode, p: Plan | null): string {
    switch (m) {
      case 'remove': return 'The stack is removed; its history stays readable.'
      case 'release': {
        const n = stack?.live.length ?? 0
        return `The stack is removed and its ${n} task${n === 1 ? '' : 's'} keep running as they are, unmanaged: nothing restores them any more.`
      }
      case 'resume': return resuming
        ? 'The stopped tasks start again with their declared params, and the engine keeps the stack as declared from now on.'
        : stack?.status === 'detached' ? 'The engine takes the stack back from the hand takeover and keeps it as declared from now on.' : ''
      case 'pause': return p && actions(p).length
        ? 'Every task of the stack stops, dependents first, hedgers too. Resume starts them again as declared.'
        : 'Nothing stops: no task of the stack runs. The stack is only marked paused.'
      case 'edit': return p && !actions(p).length ? 'Nothing restarts; the stack is stored as edited.' : ''
      default: return ''
    }
  }

  function call(confirm?: string): Promise<PlanResponse> {
    switch (mode) {
      case 'create':
      case 'edit':
        return api.putStack(target, {
          ...(kind ? { kind, params: sentParams() } : { tasks: desiredTasks(rows) }),
          owner: owner.trim() || null,
          labels: stack?.spec.labels ?? {},
          description: description.trim() || null,
        }, confirm)
      case 'resume':
        return api.resumeStack(target, confirm)
      case 'pause':
        return api.pauseStack(target, confirm)
      case 'remove':
      case 'release':
        return api.deleteStack(target, { release: mode === 'release', confirm })
    }
  }

  /** Ask the engine for the plan of what is entered; nothing changes. */
  async function review() {
    error = ''
    if (mode === 'create') {
      if (!STACK_NAME.test(newName.trim())) {
        error = 'Name the stack with letters, digits, ".", "_" or "-", starting with a letter or digit.'
        return
      }
      if ($stacks.some(s => s.spec.name === newName.trim())) {
        error = `A stack named ${newName.trim()} already exists.`
        return
      }
    }
    unfinished = {}
    /** Each process's form fields, built once for all of its unfinished inputs */
    const procFields = new Map<string, FormField[]>()
    // A class stack sends no tasks: the task editor's inputs, if it was open, don't count.
    for (const [ref, bad] of Object.entries(kind ? {} : incomplete)) {
      if (!bad) continue
      const i = ref.lastIndexOf(':')
      const [key, field] = [ref.slice(0, i), ref.slice(i + 1)]
      const row = rows.find(r => !r.removed && `${r.process}/${r.id}` === key)
      if (!row) continue
      if (!procFields.has(row.process)) procFields.set(row.process, formFields($processes.find(p => p.name === row.process)))
      const f = procFields.get(row.process)?.find(f => f.key === field)
      unfinished[key] = { ...unfinished[key], [field]: unfinishedText(f) }
    }
    kindUnfinished = {}
    if (kind) {
      for (const f of kindFields) if (kindIncomplete[f.key]) kindUnfinished[f.key] = unfinishedText(f)
    }
    if (Object.keys(unfinished).length || Object.keys(kindUnfinished).length) {
      error = 'Fix the highlighted fields.'
      return
    }
    planning = true
    try {
      if (!(await fresh())) return
      plan = (await call()).plan
      notice = ''
      previous = null
      phase = 'plan'
    } catch (e) {
      error = describeError(e)
    } finally {
      planning = false
    }
  }

  async function confirm() {
    if (!plan || planning || phase === 'applying') return
    error = ''
    phase = 'applying'
    elapsed = 0
    timer = setInterval(() => { elapsed++ }, 1000)
    try {
      if (!(await fresh())) {
        phase = 'plan'
        return
      }
      const r = await call(plan.token)
      result = r.result ?? null
      plan = r.plan
      if (result && !result.ok) {
        phase = 'result'
      } else {
        dispatch('done', { name: target, message: doneMessage(r) })
        stackWrite.set(null)
        if (mode === 'create') selectStack(target)
        if (mode === 'remove' || mode === 'release') selectStack(null)
      }
    } catch (e) {
      const rejected = e instanceof ApiError ? e.plan : null
      if (rejected) {
        previous = plan
        plan = rejected.plan
        notice = rejected.reason === 'changed'
          ? 'The plan changed since you reviewed it (a task moved, or the stack was changed elsewhere). Nothing was applied: review the new plan.'
          : 'An error blocks this plan. Nothing was applied.'
      } else {
        error = `Couldn't confirm: ${describeError(e)}. Check the stack's status, then try again: the engine re-plans first.`
      }
      phase = 'plan'
    } finally {
      if (timer) clearInterval(timer)
      timer = null
    }
  }

  function staleText(changes: string[]): string {
    if (changes.includes('created')) return `A stack named ${target} was created elsewhere since you opened this.`
    if (changes.includes('removed')) return `${target} was removed elsewhere since you opened this.`
    return `${target} was changed elsewhere since you opened this (${changes.join(', ')}): applying your edit would overwrite that.`
  }

  function doneMessage(r: PlanResponse): string {
    const n = r.result?.steps.filter(s => s.action !== 'unchanged' && s.outcome === 'done').length ?? 0
    const steps = n ? ` (${n} step${n === 1 ? '' : 's'} done)` : ''
    switch (mode) {
      case 'create': return `Created ${target}${steps}`
      case 'edit': return `Applied changes to ${target}${steps}`
      case 'resume': return `${resuming ? 'Resumed' : 'Applied again'} ${target}${steps}`
      case 'remove': return `Removed ${target}${steps}`
      case 'release': return `Released ${target}: its tasks run unmanaged`
      case 'pause': return `Paused ${target}${steps}`
    }
  }

  function back() {
    phase = 'edit'
    notice = ''
    error = ''
  }

  function close() {
    // An apply keeps going on the engine; closing only hides it, so don't close mid-way.
    if (phase === 'applying') return
    stackWrite.set(null)
  }

  function onOverlayClick(e: MouseEvent) {
    if (e.target === e.currentTarget && phase !== 'edit') close()
  }

  let foot: HTMLElement
  onMount(async () => {
    if (phase === 'edit' && mode === 'create') loadKinds()
    if (phase === 'plan') await review()
    await tick()
    foot?.querySelector<HTMLButtonElement>('button.primary, button.danger')?.focus()
  })
  // A kind's form needs the kinds, whenever one is edited: also after starting again from a
  // stack that became a class stack elsewhere.
  $: if (kind && phase === 'edit' && kinds === null) loadKinds()
  let loadingKinds = false
  /** The kinds to pick from, and the form of this stack's: none on an engine without them. */
  async function loadKinds() {
    if (loadingKinds) return
    loadingKinds = true
    try {
      kinds = await api.fetchStackKinds()
    } catch (e) {
      kinds = []
      if (kind) error = `Couldn't load the stack kinds: ${describeError(e)}`
    } finally {
      loadingKinds = false
    }
  }

  onDestroy(() => { if (timer) clearInterval(timer) })

  // Edits typed in the form: Esc and a click outside don't throw them away.
  /** The stored params as they would be sent, to tell edited ones apart */
  $: storedParams = kindDef ? canonical(pruneValues(stack?.spec.params ?? {}, kindFields)) : ''
  $: dirty = !!newName.trim() || kind !== (stack?.spec.kind ?? null)
    || (!!kindDef && canonical(pruneValues(params, kindFields)) !== storedParams)
    || rows.some(r => r.removed || !r.declared || changedFields(r.declared, r.values).length > 0)
    || owner !== (stack?.spec.owner ?? '') || description !== (stack?.spec.description ?? '')
</script>

<svelte:window on:keydown={e => e.key === 'Escape' && !(phase === 'edit' && dirty) && close()} />

<!-- svelte-ignore a11y-click-events-have-key-events a11y-no-noninteractive-element-interactions -->
<div class="overlay" on:click={onOverlayClick} role="dialog" aria-modal="true" aria-labelledby="sw-title">
  <div class="modal wide" role="document">
    <div class="modal-hdr">
      <span id="sw-title" class="sw-title">{title}</span>
      <div class="spacer"></div>
      <button class="btn ghost icon" on:click={close} aria-label="Close" disabled={phase === 'applying'}>✕</button>
    </div>

    <div class="modal-body">
      {#if stale}
        <div class="alert warn stale" role="alert" bind:this={staleEl}>
          <span>{staleText(stale.changes)} Nothing was applied.</span>
          {#if mode === 'edit' && stale.fresh}
            <button class="btn" on:click={startOver}>Start again from the stored stack</button>
          {/if}
        </div>
      {/if}
      {#if phase === 'edit'}
        {#if mode === 'create'}
          <div class="fg">
            <label class="fl" for="sw-name">Name <span class="fl-hint">{nameFrom ? `follows the ${nameFrom.title.toLowerCase()}` : 'e.g. demo-chi'}</span></label>
            <!-- svelte-ignore a11y-autofocus -->
            <input id="sw-name" class="fi mono" bind:value={newName} autocomplete="off" autofocus />
          </div>
        {/if}
        {#if mode === 'create' && kinds?.length}
          <div class="fg">
            <span class="fl">Kind <span class="fl-hint">a class that builds the tasks from params, or tasks of your own</span></span>
            <div class="kinds" role="radiogroup" aria-label="Kind">
              <button class="chip pick" class:on={kind === null} role="radio" aria-checked={kind === null} on:click={() => pickKind(null)}>Tasks</button>
              {#each kinds as k (k.kind)}
                <button class="chip pick" class:on={kind === k.kind} role="radio" aria-checked={kind === k.kind} title={k.kind} on:click={() => pickKind(k.kind)}>{displayName(k.kind)}</button>
              {/each}
            </div>
          </div>
        {:else if kind}
          <div class="fg kind-of"><span class="fl">Kind</span> <span class="kind-name" title={kind}>{displayName(kind)}</span></div>
        {/if}
        {#if !kind}
          <StackEditor bind:rows bind:incomplete {errors} {focus} />
        {:else if kindDef}
          {#key kindEpoch}
            <KindParams kind={kindDef} fields={kindFields} bind:values={params} issues={kindErrors} bind:incomplete={kindIncomplete} />
          {/key}
        {:else if kinds === null}
          <div class="muted">Loading the {displayName(kind)} form…</div>
        {:else}
          <div class="alert warn">No stack kind named <span class="mono">{kind}</span> is registered on this engine: its params can't be edited here. Applying sends them as stored.</div>
        {/if}
        <details class="details" open={mode === 'create'}>
          <summary>Owner and description</summary>
          <div class="fg">
            <label class="fl" for="sw-owner">Owner <span class="fl-hint">who runs it, e.g. desk</span></label>
            <input id="sw-owner" class="fi" bind:value={owner} autocomplete="off" />
          </div>
          <div class="fg">
            <label class="fl" for="sw-desc">Description</label>
            <input id="sw-desc" class="fi" bind:value={description} autocomplete="off" />
          </div>
        </details>
        {#if plan && (Object.keys(errors).length || Object.keys(planKindIssues).length)}
          <div class="alert">The last plan found invalid params: fix the highlighted fields.</div>
        {/if}
      {:else if !plan && error}
        <div class="alert plan-err">
          Couldn't get a plan from the engine: {error}
          <button class="btn small" on:click={review}>Try again</button>
        </div>
      {:else if !plan}
        <div class="skeleton" aria-label="Asking the engine for a plan">
          <div class="sk-bar" style="width: 45%"></div>
          <div class="sk-bar" style="width: 80%"></div>
          <div class="sk-bar" style="width: 70%"></div>
        </div>
      {:else}
        {#if notice}<div class="alert warn notice">{notice}</div>{/if}
        <div class="summary">
          <span class="sum-main">{planSummary(plan)}</span>
          {#if isBlocked}<span class="chip c-red">Blocked</span>{/if}
        </div>
        {#if consequence}<p class="sub">{consequence}</p>{/if}
        <PlanView {plan} {result} {previous} />
        {#if phase === 'applying'}
          <div class="progress" role="status">
            <span class="dot st-starting"></span>
            <span>Applying{live ? `: stack ${statusWord(live.status).toLowerCase()}` : ''} · {elapsed}s. Each start step waits until its tasks run, up to a minute.</span>
          </div>
        {:else if phase === 'result' && result}
          <div class="alert">
            {result.reason ?? 'A step failed.'} The stack is marked failed; the steps that ran stay as they are.{mode === 'pause' ? ' Stop the rest by hand, or try again.' : ''}
          </div>
        {/if}
      {/if}
    </div>

    <div class="modal-foot" bind:this={foot}>
      {#if error && (plan || phase === 'edit')}<div class="ferr foot-err" role="alert">{error}</div>{/if}
      {#if phase === 'edit'}
        <button class="btn" on:click={close}>Cancel</button>
        <button class="btn primary" on:click={review} disabled={planning || (mode === 'edit' && !dirty)} title={mode === 'edit' && !dirty ? 'Change a param, or add or remove a task, first' : ''}>{planning ? 'Planning…' : 'Review plan'}</button>
      {:else if phase === 'result'}
        <button class="btn primary" on:click={close}>Close</button>
      {:else}
        {#if isBlocked && phase === 'plan'}
          <div class="foot-why">Blocked by the errors above.</div>
        {/if}
        {#if mode === 'edit' || mode === 'create'}
          <button class="btn" on:click={back} disabled={phase === 'applying'}>Back to edit</button>
        {:else}
          <button class="btn" on:click={close} disabled={phase === 'applying'}>Cancel</button>
        {/if}
        <button
          class="btn {mode === 'remove' ? 'danger solid' : 'primary'}"
          on:click={confirm}
          disabled={!plan || planning || phase === 'applying' || !!stale || isBlocked}
          title={stale ? 'The stack changed elsewhere: start again from it' : isBlocked ? 'Blocked: change the stack' : ''}
        >
          {#if phase === 'applying'}Applying…{:else if planning}Planning…{:else}{confirmLabel}{/if}
        </button>
      {/if}
    </div>
  </div>
</div>

<style>
  .wide { width: 680px; }
  .sw-title { overflow-wrap: anywhere; min-width: 0; }
  .summary { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; margin-bottom: var(--s1); }
  .sum-main { font-size: var(--fs-lg); font-weight: 600; }
  .sub { font-size: var(--fs-sm); color: var(--text-3); margin-bottom: var(--s4); }
  .notice { margin-bottom: var(--s3); }
  .stale { margin-bottom: var(--s3); display: flex; flex-direction: column; gap: var(--s2); align-items: flex-start; }
  .kinds { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .kind-name { font-size: var(--fs-md); font-weight: 600; }
  .kind-of { display: flex; align-items: baseline; gap: var(--s2); }
  .kind-of .fl { margin-bottom: 0; }
  .details { margin-top: var(--s4); }
  .details summary { cursor: pointer; font-size: var(--fs-sm); color: var(--text-2); margin-bottom: var(--s3); }
  .plan-err { display: flex; flex-direction: column; gap: var(--s2); align-items: flex-start; }
  .progress { margin-top: var(--s4); display: flex; align-items: baseline; gap: var(--s2); font-size: var(--fs-sm); color: var(--text-2); }
  .skeleton { display: flex; flex-direction: column; gap: var(--s3); padding: var(--s2) 0; }
  .sk-bar { height: 12px; border-radius: 4px; background: var(--surface-2); }
  .modal-foot { flex-wrap: wrap; align-items: center; }
  .foot-why { flex: 1; min-width: 180px; font-size: var(--fs-sm); color: var(--text-3); }
  .foot-err { flex-basis: 100%; margin: 0 0 var(--s1); text-align: right; }
  .btn.danger.solid { background: var(--red); border-color: var(--red); color: #fff; }
  .btn.danger.solid:hover:not(:disabled) { filter: brightness(.94); background: var(--red); }

  @media (max-width: 720px) {
    .modal-foot .btn { height: 40px; flex: 1; }
    .modal-hdr .btn.icon { width: 40px; height: 40px; }
    .details summary { min-height: 40px; display: flex; align-items: center; gap: var(--s2); }
    .details summary::before { content: '▸'; color: var(--text-3); }
    .details[open] summary::before { content: '▾'; }
    .foot-why { flex: 1; min-width: 180px; font-size: var(--fs-sm); color: var(--text-3); }
  .foot-err { text-align: left; }
  }
</style>
