<!--
  Start a task of a process, or edit the params of one (with `id`): the process's params as one table. Starting sends
  every param, the defaults included, as before; an edit restarts the task with what the table holds, and only once
  something changed. The engine's refusal lands on the cell it is about; what no cell holds is said in the bar.
  Editing a task that a stack declares takes it out of the stack's hands: the bar says so before anything is sent,
  with the way to edit the stack instead.
-->
<script lang="ts">
  import { getContext, onDestroy } from 'svelte'
  import { afterNavigate } from '$app/navigation'
  import * as api from '$lib/api'
  import { ApiError, describeError } from '$lib/api'
  import { formAsset } from '$lib/assets'
  import { tasks } from '$lib/live'
  import { PAGES, editStackHref, newTaskHref, taskHref } from '$lib/routes'
  import { DETACH_MEANS, watched } from '$lib/stacks'
  import { isLive } from '$lib/status'
  import { loaded, processes, stacks, taskStack } from '$lib/stores'
  import { toast } from '$lib/ui/toast'
  import { canonical, codeSpans, formFields, initialValues, isBlank, issuesByPath, paramIssues, pathWords, strayIssues } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import FormPage from './FormPage.svelte'
  import ParamForm from './ParamForm.svelte'
  import { FOLD_AFTER, Undo, cellField, changes, newDoc, problems, sections, tidy, wasText, withoutIssues } from './model'
  import type { Doc, Help } from './model'
  import { showValue } from './text'

  export let process: string
  /** The task whose params are edited; null starts a new one */
  export let id: string | null = null

  const refresh = getContext<(() => Promise<void>) | undefined>('refresh')
  const edit = id !== null

  type State = { id: string, doc: Doc }
  let state: State | null = null
  /** The state the form opened with: leaving it as it is loses nothing */
  let initial: State | null = null
  /** The params the task has now (an edit) */
  let before: Record<string, unknown> | undefined = undefined
  const undo = new Undo<State>()

  let page: FormPage
  let issues: Issues = {}
  let error = ''
  /** Tasks it requires that are not running: the engine refused to start it */
  let missing: string[] = []
  let tried = false
  let busy = false
  let only = false
  let query = ''
  let miss = false
  let help: Help | null = null
  /** The reader left while the engine was asked: its answer is said in a toast, the form is gone */
  let gone = false
  onDestroy(() => { gone = true })

  /** Blank values are not sent: the process's defaults apply. */
  const filled = (values: Record<string, unknown>) => Object.fromEntries(Object.entries(values).filter(([, v]) => v !== null && v !== ''))

  $: proc = $processes.find(p => p.name === process) ?? null
  $: fields = formFields(proc)
  $: task = edit ? $tasks.find(t => t.key === `${process}/${id}`) ?? null : null
  // Read once, when the data is in: what the feed brings meanwhile does not touch what was typed.
  $: if (!state && proc && (!edit || task)) {
    before = task?.params
    state = initial = { id: id ?? '', doc: newDoc(filled({ ...initialValues(proc), ...before })) }
  }

  // The task was restarted elsewhere with other params: the form follows it, so that sending changes only what was
  // changed here. What was not touched reads as the task has it now; an edit stays, against the value there now.
  $: if (state && proc && task && !busy && canonical(task.params) !== canonical(before)) follow(task.params)
  function follow(now: Record<string, unknown>) {
    if (!state || !proc) return
    const [was, next] = [before, now].map(p => filled({ ...initialValues(proc), ...p }))
    const values = { ...state.doc.values }
    for (const k of new Set([...Object.keys(was), ...Object.keys(next)])) {
      if (canonical(values[k]) !== canonical(was[k])) continue
      if (k in next) values[k] = next[k]
      else delete values[k]
    }
    before = now
    state = { ...state, doc: { ...state.doc, values } }
  }

  /** In the order of the form, so "json" reads as the table does. */
  function inOrder(values: Record<string, unknown>): Record<string, unknown> {
    const keys = fields.map(f => f.key)
    return Object.fromEntries([...keys.filter(k => k in values), ...Object.keys(values).filter(k => !keys.includes(k))].map(k => [k, values[k]]))
  }

  $: secs = state ? sections(fields, state.doc, { base: before, issues }) : []
  $: probs = state ? problems(secs, state.doc) : {}
  $: changed = edit ? changes(secs) : []
  $: sent = state ? inOrder(filled(tidy(state.doc.values, fields, state.doc.removed, [], before))) : {}
  $: runId = state?.id.trim() ?? ''
  $: existing = !edit && runId ? $tasks.find(t => t.key === `${process}/${runId}`) ?? null : null
  // An id is one part of the task's address.
  $: idErr = edit ? '' : runId.includes('/') ? 'An id cannot have "/" in it.' : /^\.\.?$/.test(runId) ? 'An id cannot be "." or "..".' : !tried ? ''
    : !runId ? 'Give the task an id.' : existing && isLive(existing.status) ? `${existing.key} is already there. Pick another id.` : ''
  /** The stack that declares the task and still keeps it: a restart with other params detaches it */
  $: stackName = edit ? $taskStack[`${process}/${id}`] ?? null : null
  $: loose = stackName && $stacks.some(x => x.spec.name === stackName && watched(x)) ? stackName : null
  $: marked = (idErr ? 1 : 0) + Object.values(probs).filter(p => tried || p !== 'required').length + Object.keys(issues).length - Object.keys(strayIssues(issues, fields, sent)).length

  function showError(e: unknown) {
    if (e instanceof ApiError && Array.isArray(e.detail)) {
      issues = paramIssues(issuesByPath(e.detail))
      // What no cell shows (an unknown key, say) is said in words.
      error = Object.entries(strayIssues(issues, fields, sent)).map(([path, msg]) => path ? `${pathWords(path)}: ${msg}` : msg).join('; ')
      void page.toFirstError()
      return
    }
    error = describeError(e)
    missing = e instanceof ApiError ? e.missing : []
  }

  async function submit() {
    if (busy || !state || !proc || (edit && !changed.length)) return
    tried = true
    error = ''
    missing = []
    issues = {}
    const stop = !edit && (!runId || runId.includes('/') || /^\.\.?$/.test(runId) || (existing && isLive(existing.status)))
    if (stop || Object.keys(problems(secs, state.doc)).length) return void page.toFirstError()
    busy = true
    const key = `${process}/${runId}`
    const was = before
    const said = changed.flatMap(c => {
      const f = c.row && cellField(c.sec, c.col, c.row)
      return f && c.row && c.col.base ? [`${c.row.key} ${wasText(f, c.col.base[c.row.key])} → ${showValue(f, isBlank(c.col.value[c.row.key]) ? f.default : c.col.value[c.row.key]) || 'none'}`] : []
    })
    try {
      if (edit) await api.restartTask(process, runId, sent)
      else await api.startTask(process, runId, sent)
    } catch (e) {
      if (gone) return void toast(`Could not ${edit ? 'restart' : 'start'} ${key}: ${describeError(e)}`, { tone: 'bad' })
      showError(e)
      busy = false
      return
    }
    // Done: say so and go there first. The lists catch up on their own, and a hiccup there must not hide the result.
    if (edit && was) {
      toast(`Restarted ${key} with ${said.join(', ') || 'new params'}`, { undo: async () => { await api.restartTask(process, runId, was); await refresh?.() } })
    }
    void refresh?.()?.catch(() => {})
    if (!gone) void page.leave(taskHref(key), true)
  }

  /**
   * A new one starts at its id: the one thing no default fills in. Not on a touch screen, where that would raise the
   * keyboard. The router moves the focus to the top of a page it went to, once it is drawn: taken again after that.
   */
  let firstEl: HTMLInputElement | undefined
  function first(node: HTMLInputElement) {
    firstEl = node
    if (typeof matchMedia !== 'function' || !matchMedia('(pointer: coarse)').matches) node.focus()
  }
  afterNavigate(() => { if (firstEl?.isConnected && document.activeElement === document.body) first(firstEl) })

  /** The changes given up, and the state without them: they are offered back until that state is edited */
  let discarded: { from: State, to: State } | null = null
  $: if (discarded && state !== discarded.to) discarded = null

  function discard() {
    if (!state || !proc) return
    const from = state
    undo.step(state)
    state = { id: id ?? '', doc: newDoc(filled({ ...initialValues(proc), ...before })) }
    discarded = { from, to: state }
    issues = {}
    error = ''
  }

  function setDoc(doc: Doc) {
    if (state) state = { ...state, doc }
  }
</script>

{#if state && proc}
  <FormPage
    bind:this={page} verb={edit ? 'edit' : 'start'} changes={edit ? changed.length : null} bind:only bind:query {miss} {help}
    find={secs.reduce((n, s) => n + s.rows.length, 0) > FOLD_AFTER}
    json={sent} jsonWas={edit ? before : undefined} fix={marked} {error} titleError={idErr} fixing={edit && !changed.length && marked > 0}
    primary={edit ? (changed.length ? `Restart with ${changed.length} ${changed.length === 1 ? 'change' : 'changes'}` : marked ? `${marked} to fix` : 'No changes') : 'Start'}
    {busy} idle={edit && !changed.length && !marked} back={edit ? taskHref(`${process}/${id}`) : PAGES.tasks}
    dirty={edit ? changed.length > 0 || Object.keys(state.doc.raw).length > 0 : state !== initial}
    note={existing && !isLive(existing.status) ? `${existing.key} is stopped: this starts it again` : ''}
    discarded={!!discarded} on:submit={submit} on:discard={discard} on:restore={() => { if (discarded) state = discarded.from }}
    on:step={() => state && undo.step(state)}
    on:undo={() => { const s = state && undo.back(state); if (s) state = s }}
  >
    <svelte:fragment slot="title">
      {#if edit}{process}/{id}{:else}{process}/<input
          use:first class="id" type="text" placeholder="id" aria-label="Task id" aria-invalid={idErr ? 'true' : undefined} size={Math.max(4, state.id.length + 1)}
          autocomplete="off" autocapitalize="off" spellcheck="false" value={state.id}
          on:focus={() => { help = { name: 'id', item: '', about: proc?.declaration?.id ? 'The process works its id out from the params. Another one is refused.' : `Tells this task from the other ${process} tasks.`, facts: '', at: 'title' } }}
          on:beforeinput={() => state && undo.step(state)}
          on:input={e => { if (state) state = { ...state, id: e.currentTarget.value } }}
        />
      {/if}
    </svelte:fragment>
    <svelte:fragment slot="lede">
      {#if proc.description && !edit}
        <p class="doc lede">{#each codeSpans(proc.description.trim()) as part}{#if part.code}<code>{part.text}</code>{:else}{part.text}{/if}{/each}</p>
      {/if}
    </svelte:fragment>
    {#if fields.length === 0 && Object.keys(state.doc.values).length === 0}<p class="doc">This process takes no params.</p>{/if}
    <ParamForm
      {secs} doc={state.doc} {issues} problems={probs} strict={tried} {query} {only} {help} bind:miss asset={formAsset(fields, state.doc.values)}
      on:change={e => setDoc(e.detail)} on:clear={e => { issues = withoutIssues(issues, e.detail) }} on:help={e => { help = e.detail }}
    />
    <svelte:fragment slot="plan">
      {#if loose}
        <p class="loose">{loose} {DETACH_MEANS}. <a href={editStackHref(loose, `${process}/${id}`)}>Edit the stack instead</a></p>
      {/if}
      {#if missing.length}
        <p class="missing" role="alert">It requires these, and they are not running. Start them first: {#each missing as m, i (m)}{i ? ', ' : ''}<a href={taskHref(m)}>{m}</a>{/each}</p>
      {/if}
    </svelte:fragment>
  </FormPage>
{:else if $loaded && !proc}
  <p class="doc">No process named <span class="mono">{process}</span> is registered on this engine. <a class="link" href={newTaskHref()}>Pick another</a></p>
{:else if $loaded && edit && !task}
  <p class="doc">There is no task <span class="mono">{process}/{id}</span>. <a class="link" href={PAGES.tasks}>All tasks</a></p>
{/if}

<style>
  .id {
    font: inherit; letter-spacing: inherit; color: var(--text); min-width: 4ch; max-width: 100%; padding: 0; background: none;
    border: 0; border-bottom: 1px dashed var(--border-2); outline: 0; border-radius: 0;
  }
  .id:focus { border-bottom: 1px solid var(--text); }
  .id[aria-invalid='true'] { border-bottom-color: var(--red); }
  .id::placeholder { color: var(--muted-2); opacity: 1; font-weight: 400; }
  @media (max-width: 768px) { .id { min-height: 40px; } }
  .doc { max-width: 600px; margin: 0 0 22px; font-size: 13px; line-height: 20px; color: var(--muted); overflow-wrap: anywhere; }
  .doc code { font: 12.5px var(--font-data); color: var(--text-soft); }
  /* Up into the room the title keeps under it. */
  .lede { margin-top: -14px; }
  .loose { padding-bottom: 10px; font-size: 12.5px; line-height: 18px; color: var(--yellow-text); overflow-wrap: anywhere; }
  .loose a { color: var(--text); text-decoration: underline; text-decoration-color: var(--border-2); text-underline-offset: 3px; }
  .loose a:hover { text-decoration-color: currentColor; }
  .missing { padding-bottom: 10px; font-size: 12.5px; line-height: 18px; color: var(--red-text); overflow-wrap: anywhere; }
  .missing a { font-family: var(--font-data); color: inherit; text-decoration: underline; text-underline-offset: 3px; }
</style>
