<!--
  Declare a stack, or edit one (with `name`). A stack of a kind is its kind's params as tables; one written as a list
  of tasks is a table per process, a column per task, the same cells. Nothing is applied from the form itself: the
  button first asks the engine for its plan, which shows right above it (a line per task that stops, restarts or
  starts), and only then applies exactly that plan, by its token. If the engine answers with another plan, that one
  shows instead and nothing was applied. A change made elsewhere since the form opened stops it, and offers to start
  again from what is stored. An apply that stops part way leaves for the stack's page: the stack is stored as edited
  by then, and "Apply again" there carries on.
  Who runs it and the line about it come last, behind one row, unless one of them was changed or is searched for.
  "+ task" lists the processes the stack has no task of yet, as the page that starts a task does.
-->
<script lang="ts">
  import { getContext, onDestroy, onMount, tick } from 'svelte'
  import { afterNavigate } from '$app/navigation'
  import * as api from '$lib/api'
  import { ApiError, describeError } from '$lib/api'
  import { formAsset, nameField } from '$lib/assets'
  import PlanView from '$lib/components/PlanView.svelte'
  import { lastWrite } from '$lib/pages/stacks/result'
  import { PAGES, stackHref } from '$lib/routes'
  import { STACK_NAME, actions, blocked, doneSentence, planChanges, sendParams, specChanges } from '$lib/stacks'
  import { processes, stacks, stacksLoaded } from '$lib/stores'
  import type { ApplyResult, DesiredTask, Finding, FormField, Plan, PlanStep, StackKind, StackState } from '$lib/types'
  import { toast } from '$lib/ui/toast'
  import { codeSpans, formFields, initialValues, isBlank, isRecord, issuesByPath, paramIssues, pathWords, pruneValues, strayIssues } from '$lib/utils'
  import type { Issues } from '$lib/utils'
  import FormPage from './FormPage.svelte'
  import ParamForm from './ParamForm.svelte'
  import ProcessList from './ProcessList.svelte'
  import { FOLD_AFTER, Undo, asStored, byKey, changes, newDoc, pathKey, problems, rowFound, sections, tidy, withoutIssues } from './model'
  import type { Doc, Help, Section } from './model'
  import { firstSentence } from './text'

  /** The stack edited; null declares a new one */
  export let name: string | null = null
  /** A task key whose column gets the focus first */
  export let focus: string | null = null
  /** How long a plan must have been in sight before it can be applied, in ms: a second click meant for "Review plan" must not apply it */
  export let guard = 500

  const refresh = getContext<(() => Promise<void>) | undefined>('refresh')
  const edit = name !== null
  /** What a new stack is built from when it is no kind: tasks listed one by one */
  const TASKS = 'tasks'

  type State = {
    name: string
    /** What the stack is: its kind (a new one), owner and description */
    meta: Doc
    /** A kind's params, or the tasks by process: `{ mid: [{ id: 'btc', market: … }] }` */
    doc: Doc
  }
  let state: State | null = null
  let initial: State | null = null
  const undo = new Undo<State>()

  /** The stack as it was when the form opened (or was started again from): the edit sends its labels. */
  let stack: StackState | null = null
  /** The registered kinds; null until loaded, empty on an engine without them */
  let kinds: StackKind[] | null = null
  let page: FormPage
  let root: HTMLElement

  let plan: Plan | null = null
  let planEl: HTMLElement
  /** When the plan in sight arrived */
  let plannedAt = 0
  /** The state the plan is of: any edit since makes it old, and it is asked for again */
  let planned: State | null = null
  /** The plan a confirm was answered with another for, to mark what is new */
  let previous: Plan | null = null
  let dropped: PlanStep[] = []
  let notice = ''
  /** Set when the stack changed elsewhere since the form opened: applying would overwrite that */
  let stale: { changes: string[], fresh: StackState | null } | null = null
  let planning = false
  let applying = false
  let issues: Issues = {}
  /** The plan's findings that are on a cell: the plan does not say them again */
  let placed: Finding[] = []
  /** The reader left while the engine was asked */
  let gone = false
  /** A new stack's name that was found taken when its plan was asked for */
  let taken = ''
  let error = ''
  let tried = false
  let only = false
  let query = ''
  let miss = false
  let help: Help | null = null
  /** The name last filled in from the kind's asset: the name follows it while it still reads this */
  let filledName = ''

  // ── what is edited ──────────────────────────────────────────────────────────

  /** The row that names a task; `@id` where its process, or a stored task of it, has a param called `id`. */
  function idKey(process: string): string {
    const taken = formFields($processes.find(p => p.name === process)).some(f => f.key === 'id')
      || !!stack?.spec.tasks.some(t => t.process === process && 'id' in t.params)
    return taken ? '@id' : 'id'
  }

  /** A stack's tasks as the form holds them: by process, each with its id on a row of its own. */
  function byProcess(tasks: DesiredTask[], ..._reads: unknown[]): Record<string, unknown> {
    const out: Record<string, Record<string, unknown>[]> = {}
    for (const t of tasks) (out[t.process] ??= []).push({ [idKey(t.process)]: t.id, ...t.params })
    return out
  }

  const text = (v: unknown) => typeof v === 'string' ? v : ''
  const metaOf = (s: StackState | null) => Object.fromEntries(Object.entries({ owner: s?.spec.owner, description: s?.spec.description }).filter(([, v]) => !isBlank(v)))

  function seed(s: StackState | null): State {
    const kind = s?.spec.kind ?? null
    return { name: '', meta: newDoc(metaOf(s)), doc: newDoc(kind ? { ...(s?.spec.params ?? {}) } : byProcess(s?.spec.tasks ?? [], s)) }
  }

  // Read once, when the data is in: what the feed brings meanwhile does not touch what was typed.
  $: if (!state && (!edit || $stacksLoaded)) {
    stack = edit ? $stacks.find(s => s.spec.name === name) ?? null : null
    if (!edit || stack) state = initial = seed(stack)
  }

  $: kind = edit ? stack?.spec.kind ?? null : state && text(state.meta.values.kind) !== TASKS ? text(state.meta.values.kind) || null : null
  $: kindDef = kind ? kinds?.find(k => k.kind === kind) ?? null : null
  $: if (kind && kinds === null) void loadKinds()
  let loadingKinds = false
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
  onMount(() => { if (!edit) void loadKinds() })
  onDestroy(() => { gone = true })

  /** The row over the tables: what a new stack is built from. */
  $: kindFieldList = (!edit && kinds?.length ? [{
    key: 'kind', title: 'kind', type: 'enum' as const, enum: [TASKS, ...kinds.map(k => k.kind)], default: TASKS, required: false,
    description: 'Tasks you list one by one, or a kind that builds them from a few params.',
  }] : []) satisfies FormField[]
  /** The rows after the tables: who runs it, and a line about it. */
  const ABOUT = ['owner', 'description']
  const aboutFields = [
    { key: 'owner', title: 'owner', type: 'string' as const, enum: [], default: undefined, required: false, description: 'Who runs it.' },
    { key: 'description', title: 'description', type: 'string' as const, enum: [], default: undefined, required: false, description: 'One line under its name.' },
  ] satisfies FormField[]

  /** The part of the stack's own rows (`meta`) that one table holds, and that part put back once edited. */
  function part(doc: Doc, keys: string[]): Doc {
    const own = <T,>(o: Record<string, T>) => Object.fromEntries(Object.entries(o).filter(([k]) => keys.includes(k)))
    return { ...doc, values: own(doc.values), raw: own(doc.raw) }
  }
  function joined(doc: Doc, keys: string[], next: Doc): Doc {
    const rest = <T,>(o: Record<string, T>) => Object.fromEntries(Object.entries(o).filter(([k]) => !keys.includes(k)))
    return { ...doc, values: { ...rest(doc.values), ...next.values }, raw: { ...rest(doc.raw), ...next.raw } }
  }

  /** A process's tasks as a list of objects: its id, then its params. A process this engine lacks keeps its params as JSON. */
  function taskList(process: string, ..._reads: unknown[]): FormField {
    const proc = $processes.find(p => p.name === process)
    const id: FormField = { key: idKey(process), title: 'id', type: 'string', enum: [], default: undefined, required: true, description: `Tells this task from the other ${process} tasks of the engine.` }
    return {
      key: process, title: process, type: 'array', fields: [id, ...formFields(proc)], enum: [], default: undefined, required: false,
      description: proc ? proc.description ?? undefined : `No process named ${process} is registered on this engine: its params are kept, and edited as JSON.`,
    }
  }

  $: kindFields = formFields(kindDef)
  // The processes are named where a table depends on them, so one that loads late draws its rows.
  $: fields = !state ? [] : kind ? kindFields : Object.keys(state.doc.values).map(p => taskList(p, $processes))
  $: base = !edit || !stack ? undefined : kind ? stack.spec.params ?? {} : byProcess(stack.spec.tasks, $processes, stack)
  $: kindDoc = state ? part(state.meta, ['kind']) : newDoc()
  $: aboutDoc = state ? part(state.meta, ABOUT) : newDoc()
  $: kindSecs = state ? sections(kindFieldList, kindDoc) : []
  $: metaSecs = state ? sections(aboutFields, aboutDoc, { base: edit ? metaOf(stack) : undefined }) : []
  /** Owner and description were asked for by hand */
  let aboutOpen = false
  $: aboutChanged = changes(metaSecs).length > 0
  /** The search is for one of them: they never answer a search for something else */
  $: aboutHit = !!query.trim() && metaSecs.some(sec => sec.rows.some(r => rowFound(sec, r, query.trim())))
  /** Nothing answers the search, here or in the tables: everything shows, as without one */
  $: noHit = miss && !aboutHit
  $: aboutShown = only ? aboutChanged : query.trim() && !noHit ? aboutHit : aboutOpen || aboutChanged || Object.keys(aboutDoc.raw).length > 0
  /** The list of processes to add a task of is open */
  let adding = false
  let addButton: HTMLButtonElement
  $: secs = state ? sections(fields, state.doc, { base, pruned: !!kind, issues }) : []
  $: probs = state ? { ...problems(secs, state.doc), ...ids(secs) } : {}
  // What was wrong with the name is said until the name changes.
  $: nameErr = edit || !tried ? '' : !STACK_NAME.test(target) ? 'Name the stack with letters, digits, ".", "_" or "-", starting with a letter or digit.'
    : target === 'new' ? 'A stack cannot be named "new": that is this page\'s address.'
    : target === taken ? `A stack named ${target} already exists.` : ''
  $: changed = edit ? [...changes(metaSecs), ...changes(secs)] : []
  $: target = name ?? state?.name.trim() ?? ''
  $: body = state ? request(state, kind, kindDef, stack) : null
  $: current = plan !== null && planned === state
  $: isBlocked = current && !!plan && blocked(plan)
  $: waiting = kind !== null && kinds === null
  $: stray = body && kind ? Object.entries(strayIssues(issues, kindFields, 'params' in body ? body.params : {})) : []
  $: marked = (nameErr ? 1 : 0) + Object.values(probs).filter(p => tried || p !== 'required').length + Object.keys(issues).length - stray.length

  /** A task without an id, or named twice (the engine would take the last one): refused here, on its id. */
  function ids(all: Section[]): Record<string, string> {
    const out: Record<string, string> = {}
    if (kind) return out
    for (const sec of all) {
      if (sec.path.length !== 1) continue
      const key = idKey(String(sec.path[0]))
      const seen = new Set<string>()
      for (const col of sec.cols) {
        const id = text(col.value[key]).trim()
        if (col.state === 'removed' || !col.sent) continue
        if (!id) {
          out[pathKey([...col.path, key])] = 'required'
          continue
        }
        if (seen.has(id)) out[pathKey([...col.path, key])] = `${sec.title}/${id} is already in this stack.`
        seen.add(id)
      }
    }
    return out
  }

  /** The tasks to declare: the declared ones in their order, removed ones left out, then the new ones. */
  function desired(s: State): DesiredTask[] {
    const out: { task: DesiredTask, at: number }[] = []
    const was = stack?.spec.tasks ?? []
    for (const [process, list] of Object.entries(s.doc.values)) {
      const key = idKey(process)
      const mine = was.map((t, i) => t.process === process ? i : -1).filter(i => i >= 0)
      const itemFields = taskList(process).fields ?? []
      ;(Array.isArray(list) ? list : []).forEach((item, i) => {
        if (!isRecord(item) || s.doc.removed.includes(pathKey([process, i]))) return
        const stored = was[mine[i]]
        const { [key]: id, ...params } = tidy(item, itemFields, s.doc.removed, [process, i], stored && { [key]: stored.id, ...stored.params })
        out.push({ task: { process, id: text(id).trim(), params: sendParams(params) }, at: mine[i] ?? was.length + out.length })
      })
    }
    return out.sort((a, b) => a.at - b.at).map(x => x.task)
  }

  /**
   * The params to send: only what differs from the defaults, and whatever the stored stack has and the edit did not
   * touch exactly as it is there, a value equal to its default included. As stored for a kind this engine lacks.
   */
  function sentParams(s: State): Record<string, unknown> {
    if (!kindDef) return s.doc.values
    const was = edit ? stack?.spec.params ?? {} : undefined
    const kept = asStored(pruneValues(s.doc.values, kindFields), s.doc.values, was) as Record<string, unknown>
    return tidy(kept, kindFields, s.doc.removed, [], was)
  }

  function request(s: State, ..._reads: unknown[]) {
    return {
      ...(kind ? { kind, params: sentParams(s) } : { tasks: desired(s) }),
      owner: text(s.meta.values.owner).trim() || null,
      labels: stack?.spec.labels ?? {},
      description: text(s.meta.values.description).trim() || null,
    }
  }

  /** What is there now, as it would be sent untouched: what "json" marks the difference from. */
  $: bodyWas = edit && initial && stack ? request(initial, kind, kindDef, stack) : undefined

  // ── a new stack's name and kind ─────────────────────────────────────────────

  /** The field a new stack of the kind is named after; null for none */
  $: nameFrom = !edit && kindDef ? nameField(kindFields) : null
  $: follow(nameFrom && state ? text(state.doc.values[nameFrom.key]).trim() : '')
  function follow(source: string) {
    if (state && state.name.trim() === filledName && source !== filledName) state = { ...state, name: filledName = source }
  }

  function setMeta(meta: Doc) {
    if (!state) return
    // Another kind, or tasks: its form starts empty.
    const fresh = !edit && text(meta.values.kind) !== text(state.meta.values.kind)
    state = { ...state, meta, doc: fresh ? newDoc() : state.doc }
    if (fresh) issues = {}
  }

  function setDoc(doc: Doc) {
    if (state) state = { ...state, doc }
  }

  /** A new task of a process: its id to type, its process's defaults; a copy keeps all but its id. */
  function taskOf(process: string, from: Record<string, unknown> | null): Record<string, unknown> {
    const { [idKey(process)]: _, ...params } = from ?? sendParams(initialValues($processes.find(p => p.name === process)))
    return { [idKey(process)]: '', ...params }
  }

  /** What a new column of a table starts with: a task, in a process's table; the form's own otherwise. */
  function newItem(sec: Section, from: Record<string, unknown> | null): Record<string, unknown> | undefined {
    return kind || sec.path.length !== 1 ? undefined : taskOf(String(sec.path[0]), from)
  }

  /** A task of a process the stack has none of yet: its table, with one column. */
  async function addProcess(process: string) {
    adding = false
    if (!state) return
    undo.step(state)
    const list = state.doc.values[process]
    const all = Array.isArray(list) ? list : []
    setDoc({ ...state.doc, values: { ...state.doc.values, [process]: [...all, taskOf(process, null)] } })
    await toColumn(process, all.length)
  }

  async function toColumn(process: string, index: number) {
    await tick()
    const el = byKey(root, 'k', pathKey([process, index, idKey(process)]))?.querySelector('textarea')
    el?.focus()
    el?.scrollIntoView?.({ block: 'center', inline: 'nearest' })
  }

  async function openAbout() {
    aboutOpen = true
    await tick()
    byKey(root, 'k', 'owner')?.querySelector('textarea')?.focus()
  }

  // The task the form was opened for (Edit params on a stack's task) is in sight, with the focus.
  let went = false
  $: if (state && focus && !went && root) {
    went = true
    const i = focus.indexOf('/')
    const [process, id] = [focus.slice(0, i), focus.slice(i + 1)]
    const list = state.doc.values[process]
    const at = Array.isArray(list) ? list.findIndex(x => isRecord(x) && x[idKey(process)] === id) : -1
    if (at >= 0) void toColumn(process, at)
  }

  // ── the plan, then applying it ──────────────────────────────────────────────

  /**
   * Whether the stored stack is still the one the edit started from. The plan's token covers only the steps, so a
   * change elsewhere to labels, owner, description or a stopped task's params would be overwritten without a 409:
   * catch it here instead.
   */
  async function fresh(): Promise<boolean> {
    let now: StackState | null
    try {
      now = await api.fetchStack(target)
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 404)) throw e
      now = null
    }
    const found = !edit ? (now ? ['created'] : []) : now ? (stack ? specChanges(stack.spec, now.spec) : []) : ['removed']
    stale = found.length ? { changes: found, fresh: now } : null
    return !stale
  }

  function staleText(found: string[]): string {
    if (found.includes('created')) return `A stack named ${target} was created elsewhere since you opened this.`
    if (found.includes('removed')) return `${target} was removed elsewhere since you opened this.`
    return `${target} was changed elsewhere since you opened this (${found.join(', ')}): applying your edit would overwrite that.`
  }

  /** Start the edit again from the stack as stored now, dropping what was typed. */
  function startOver() {
    if (edit && stale?.fresh) {
      stack = stale.fresh
      if (state) undo.step(state)
      state = initial = seed(stack)
    }
    stale = null
    plan = null
    previous = null
    dropped = []
    notice = ''
    error = ''
    issues = {}
  }

  /** The engine's field errors of a plan, on the cells they are about. */
  function planIssues(p: Plan): Issues {
    placed = []
    if (kind) {
      const f = p.errors.find(f => f.id === 'engine.invalid-stack-params')
      if (f) placed = [f]
      return f ? issuesByPath(f.data.errors) : {}
    }
    const out: Issues = {}
    const at = new Map<string, string>()
    for (const sec of secs) {
      if (sec.path.length !== 1) continue
      for (const col of sec.cols) if (col.own !== null) at.set(`${sec.title}/${text(col.value[idKey(sec.title)]).trim()}`, col.own)
    }
    for (const f of p.errors) {
      const own = typeof f.data.key === 'string' ? at.get(f.data.key) : undefined
      if (f.id !== 'engine.invalid-params' || own === undefined) continue
      placed = [...placed, f]
      for (const [path, msg] of Object.entries(issuesByPath(f.data.errors))) out[path ? `${own}.${path}` : own] = msg
    }
    return out
  }

  /** What stops the form from being sent, read now: a cell just left has its text in the state before anything redraws. */
  function stopped(): boolean {
    if (!state) return true
    const now = sections(fields, state.doc, { base, pruned: !!kind, issues })
    return !!nameErr || Object.keys({ ...problems(now, state.doc), ...ids(now) }).length > 0
  }

  /** Ask the engine for the plan of what is entered; nothing changes. */
  async function review() {
    if (!state || !body) return
    error = ''
    tried = true
    taken = !edit && $stacks.some(s => s.spec.name === target) ? target : ''
    await tick()
    if (stopped()) return void page.toFirstError()
    planning = true
    const of = state
    try {
      if (!(await fresh())) return
      plan = (await api.putStack(target, body)).plan
      planned = of
      notice = ''
      previous = null
      dropped = []
      issues = planIssues(plan)
      if (Object.keys(issues).length) void page.toFirstError()
      else void read()
    } catch (e) {
      plan = null
      // What the engine refuses about a param is said on its cell.
      if (kind && e instanceof ApiError && Array.isArray(e.detail)) {
        issues = paramIssues(issuesByPath(e.detail))
        void page.toFirstError()
      } else error = `The engine gave no plan: ${describeError(e)}`
    } finally {
      planning = false
    }
  }

  /**
   * A plan arrived: it is in sight and has the focus, so that Enter, or a second click on the button that asked for
   * it, never applies what was not read.
   */
  async function read() {
    plannedAt = Date.now()
    await page.toBar()
    planEl?.focus({ preventScroll: true })
  }

  const VERB: Record<PlanStep['action'], string> = { stop: 'stop', restart: 'restart', create: 'start', unchanged: 'keep' }

  async function confirm() {
    if (!plan || !state || !body || planning || applying) return
    if (stopped()) return void page.toFirstError()
    error = ''
    applying = true
    const of = state
    try {
      if (!(await fresh())) return
      const r = await api.putStack(target, body, plan.token)
      done(r.result ?? null)
    } catch (e) {
      const rejected = e instanceof ApiError ? e.plan : null
      if (gone) return void toast(`Could not apply ${target}: ${describeError(e)}`, { tone: 'bad' })
      if (rejected) {
        previous = plan
        plan = rejected.plan
        planned = of
        dropped = planChanges(previous, plan).dropped
        issues = planIssues(plan)
        void read()
        notice = rejected.reason === 'changed' ? 'The plan changed since you read it. Nothing was applied.' : 'An error blocks the plan now. Nothing was applied.'
      } else {
        error = `Could not confirm: ${describeError(e).replace(/\.$/, '')}. Check the stack before trying again.`
        plan = null
      }
    } finally {
      applying = false
    }
  }

  /**
   * The engine took the write: say on the stack's page how it went, and go there. One that stopped part way is
   * stored as edited and marked failed: its page says why, and "Apply again" there carries on.
   */
  function done(r: ApplyResult | null) {
    const ok = !r || r.ok
    const title = !ok ? 'It stopped part way' : edit ? 'Your changes are applied' : 'Created'
    const detail = !r ? '' : ok ? doneSentence(r) : `${r.reason ?? 'A step failed.'}`
    void refresh?.()
    if (gone) return void toast(`${target}: ${title.toLowerCase()}. ${detail}`.trim(), ok ? {} : { tone: 'bad' })
    // What went through is said in a toast, which leaves; what did not stays on the stack's page, where "Apply again" is.
    if (ok) toast(`${edit ? `Applied ${target}` : `Created ${target}`}. ${detail}`.trim())
    lastWrite.set(ok ? null : { name: target, title, detail, at: new Date().toISOString(), bad: true })
    void page.leave(stackHref(target), true)
  }

  function submit() {
    if (!state || planning || applying || waiting || (edit && !dirty)) return
    if (!(current && plan && !isBlocked && !stale)) void review()
    else if (Date.now() - plannedAt >= guard) void confirm()
  }

  /** The changes given up: they are offered back until the form is edited again */
  let discarded: State | null = null
  $: if (discarded && state !== initial) discarded = null

  function discard() {
    if (!state || !initial) return
    undo.step(state)
    discarded = state
    state = initial
    issues = {}
    error = ''
  }

  /**
   * A new one starts at its name: the one thing no default fills in. Not on a touch screen, where that would raise the
   * keyboard. The router moves the focus to the top of a page it went to, once it is drawn: taken again after that.
   */
  let firstEl: HTMLInputElement | undefined
  function first(node: HTMLInputElement) {
    firstEl = node
    if (typeof matchMedia !== 'function' || !matchMedia('(pointer: coarse)').matches) node.focus()
  }
  afterNavigate(() => { if (firstEl?.isConnected && document.activeElement === document.body) first(firstEl) })

  $: dirty = !!state && (edit ? changed.length > 0 || Object.keys(state.doc.raw).length > 0 : state !== initial)
  $: primary = current && plan && !isBlocked && !stale
    ? (!edit ? 'Create stack' : actions(plan).length ? 'Apply changes' : 'Save')
    : edit && !dirty ? 'No changes' : 'Review plan'
  $: absent = !kind && state ? $processes.filter(p => !(p.name in (state?.doc.values ?? {}))) : []
</script>

{#if state}
  <div bind:this={root}>
    <FormPage
      bind:this={page} verb={edit ? 'edit' : 'new stack'} changes={edit ? changed.length : null} bind:only bind:query {help}
      find={secs.reduce((n, s) => n + s.rows.length, 0) > FOLD_AFTER} miss={noHit}
      json={body} jsonWas={bodyWas} fix={marked} {error} titleError={nameErr} {primary} busy={planning || applying} idle={(edit && !dirty) || waiting}
      back={edit ? stackHref(target) : PAGES.stacks} {dirty} tall={current && !!plan}
      discarded={!!discarded} on:submit={submit} on:discard={discard} on:restore={() => { if (discarded) state = discarded }}
      on:step={() => state && undo.step(state)}
      on:undo={() => { const s = state && undo.back(state); if (s) state = s }}
    >
      <svelte:fragment slot="title">
        {#if edit}{name}{:else}
          <input
            use:first class="id" type="text" placeholder="name" aria-label="Stack name" aria-invalid={nameErr ? 'true' : undefined} size={Math.max(6, state.name.length + 1)}
            autocomplete="off" autocapitalize="off" spellcheck="false" value={state.name}
            on:focus={() => { help = { name: 'name', item: '', about: nameFrom ? `Follows the ${nameFrom.key} until you type one.` : 'Names the stack: letters, digits, ".", "_" or "-".', facts: '', at: 'title' } }}
            on:beforeinput={() => state && undo.step(state)}
            on:input={e => { if (state) state = { ...state, name: e.currentTarget.value } }}
          />
        {/if}
      </svelte:fragment>
      <svelte:fragment slot="lede">
        {#if kindDef?.doc}<p class="doc lede">{#each codeSpans(firstSentence(kindDef.doc)) as part}{#if part.code}<code>{part.text}</code>{:else}{part.text}{/if}{/each}</p>{/if}
      </svelte:fragment>

      {#if kindSecs.length && kindFieldList.length && !only}
        <div class="meta">
          <ParamForm secs={kindSecs} doc={kindDoc} {help} on:change={e => state && setMeta(joined(state.meta, ['kind'], e.detail))} on:help={e => { help = e.detail }} />
        </div>
      {/if}
      {#if stray.length}
        <div class="stray" role="alert">{#each stray as [path, msg] (path)}<p><b>{path ? pathWords(path) : 'params'}</b>: {msg}</p>{/each}</div>
      {/if}
      {#if waiting}
        <p class="doc late" role="status">Loading the {kind} form</p>
      {:else if kind && !kindDef}
        <p class="doc">No stack kind named <span class="mono">{kind}</span> is registered on this engine: its params are kept, and edited as JSON.</p>
      {:else if kind && kindFields.length === 0}
        <p class="doc">This kind takes no params.</p>
      {/if}
      {#if !waiting}
        <ParamForm
          {secs} doc={state.doc} {issues} problems={probs} strict={tried} {query} {only} {help} others={aboutHit} bind:miss seed={newItem}
          asset={kind ? formAsset(kindFields, state.doc.values) : null}
          on:change={e => setDoc(e.detail)} on:clear={e => { issues = withoutIssues(issues, e.detail) }} on:help={e => { help = e.detail }}
        />
      {/if}
      {#if !only && (!query.trim() || noHit)}
        {@const canAdd = !kind && absent.length > 0}
        {#if canAdd || !aboutShown}
          <div class="more">
            {#if canAdd}<button type="button" class="plus" bind:this={addButton} aria-expanded={adding} on:click={() => { adding = !adding }}>+ task</button>{/if}
            {#if !aboutShown}<button type="button" class="plus" on:click={openAbout}>+ owner and description</button>{/if}
          </div>
        {/if}
        {#if canAdd && adding}
          <div class="add">
            <ProcessList processes={absent} label="Processes to add a task of" focus on:pick={e => addProcess(e.detail)} on:close={() => { adding = false; addButton?.focus() }} />
          </div>
        {/if}
      {/if}
      {#if aboutShown}
        <div class="about">
          <ParamForm secs={metaSecs} doc={aboutDoc} query={aboutHit ? query : ''} {only} {help} on:change={e => state && setMeta(joined(state.meta, ABOUT, e.detail))} on:help={e => { help = e.detail }} />
        </div>
      {/if}

      <div class="plan" slot="plan" role="group" tabindex="-1" bind:this={planEl} aria-label="The engine's plan">
        {#if stale}
          <div class="say warn" role="alert">
            <p>{staleText(stale.changes)} Nothing was applied.</p>
            {#if edit && stale.fresh}<button type="button" class="btn" on:click={startOver}>Start again from the stored stack</button>{/if}
          </div>
        {/if}
        {#if current && plan}
          {#if notice}
            <p class="say warn changed" role="alert">{notice}{#if dropped.length}{' '}No longer in it: {dropped.map(s => `${VERB[s.action]} ${s.key}`).join(', ')}.{/if}</p>
          {/if}
          <div class="steps"><PlanView {plan} {previous} said={placed} /></div>
        {/if}
      </div>
    </FormPage>
  </div>
{:else if $stacksLoaded && edit}
  <p class="doc">There is no stack named <span class="mono">{name}</span>. <a class="link" href={PAGES.stacks}>All stacks</a></p>
{/if}

<style>
  .id {
    font: inherit; letter-spacing: inherit; color: var(--text); min-width: 6ch; max-width: 100%; padding: 0; background: none;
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
  .meta { margin-bottom: 22px; }
  .about { margin-top: 22px; }
  .more { display: flex; flex-wrap: wrap; gap: 0 24px; margin-top: 16px; }
  .plus { min-height: 28px; padding: 0; border: 0; background: none; cursor: pointer; font: 12.5px var(--font-data); color: var(--muted); }
  .plus:hover, .plus[aria-expanded='true'] { color: var(--text); }
  .add { margin-top: 8px; }
  @media (max-width: 768px) { .plus { min-height: 40px; } }
  .stray { margin-bottom: 16px; font-size: 12.5px; line-height: 18px; color: var(--red-text); overflow-wrap: anywhere; }

  .plan { display: flex; flex-direction: column; outline: 0; }
  .say { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; padding: 0 0 10px; font-size: 12.5px; line-height: 18px; color: var(--yellow-text); overflow-wrap: anywhere; }
  .steps { max-height: 30vh; overflow-y: auto; overscroll-behavior: contain; margin-bottom: 12px; }
  /* On a phone the bar goes with the page while it holds a plan: the whole plan, no scroll inside a scroll. */
  @media (max-width: 768px) { .steps { max-height: none; overflow: visible; } }
</style>
