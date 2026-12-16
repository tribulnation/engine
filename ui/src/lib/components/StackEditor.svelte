<!--
  A stack's tasks as forms: each task's params by its process's schema (the same inputs as
  Start task), a revert per changed field, remove and add. Nothing is sent from here: the
  caller asks the engine for a plan of `rows`.
-->
<script context="module" lang="ts">
  /** One task in the editor; `declared` is null for a task added here. */
  export type EditRow = {
    process: string
    id: string
    values: Record<string, unknown>
    declared: Record<string, unknown> | null
    removed: boolean
    /** Bumped on a revert, to recreate the inputs */
    epoch: number
  }
</script>

<script lang="ts">
  import { onMount, tick } from 'svelte'
  import { processes } from '$lib/stores'
  import { formFields, initialValues } from '$lib/utils'
  import { changedFields, taskKey } from '$lib/stacks'
  import FieldInput from './FieldInput.svelte'
  import FieldLabel from './FieldLabel.svelte'

  export let rows: EditRow[]
  /** Field errors from the last plan, by task key and field */
  export let errors: Record<string, Record<string, string>> = {}
  /** Fields holding text that isn't a number yet, by `key:field` */
  export let incomplete: Record<string, boolean> = {}

  let adding = false
  let addProcess = ''
  let addId = ''
  let addErr = ''

  $: procs = $processes
  // A few tasks start open; a task the last plan found invalid params on opens.
  /** A task key to open and scroll to first (Modify params… on that task) */
  export let focus: string | null = null

  let open = new Set<string>(rows.length <= 3 ? rows.map(taskKey) : [])
  if (focus) open.add(focus)
  let root: HTMLElement
  onMount(async () => {
    if (!focus) return
    await tick()
    const el = root?.querySelector<HTMLElement>('.task.focus')
    el?.scrollIntoView?.({ block: 'nearest' })
    el?.querySelector<HTMLElement>('input, select, textarea')?.focus()
  })
  $: for (const key of Object.keys(errors)) if (!open.has(key)) { open.add(key); open = open }

  function toggle(key: string) {
    if (open.has(key)) open.delete(key)
    else open.add(key)
    open = open
  }

  function setValue(i: number, field: string, v: unknown) {
    rows[i].values = { ...rows[i].values, [field]: v }
    rows = rows
  }

  function revert(i: number, field: string) {
    const declared = rows[i].declared ?? {}
    rows[i].values = { ...rows[i].values, [field]: declared[field] }
    rows[i].epoch++
    rows = rows
  }

  function changes(r: EditRow): string[] {
    return r.declared ? changedFields(r.declared, r.values) : []
  }

  function remove(i: number) {
    if (rows[i].declared) rows[i].removed = !rows[i].removed
    else rows.splice(i, 1)
    rows = rows
  }

  function add() {
    addErr = ''
    const id = addId.trim()
    if (!addProcess) { addErr = 'Pick a process.'; return }
    if (!id) { addErr = 'Give the task an id, e.g. btc.'; return }
    const key = `${addProcess}/${id}`
    if (rows.some(r => taskKey(r) === key)) { addErr = `${key} is already in this stack.`; return }
    const proc = procs.find(p => p.name === addProcess)
    rows = [...rows, { process: addProcess, id, values: initialValues(proc), declared: null, removed: false, epoch: 0 }]
    open.add(key)
    open = open
    adding = false
    addProcess = ''
    addId = ''
  }

  function summary(r: EditRow): string {
    if (r.removed) return 'removed: the plan stops it'
    if (!r.declared) return 'new'
    const c = changes(r)
    return c.length ? `${c.length} change${c.length === 1 ? '' : 's'}: ${c.join(', ')}` : ''
  }
</script>

<div class="editor" bind:this={root}>
  {#each rows as r, i (taskKey(r))}
    {@const key = taskKey(r)}
    {@const proc = procs.find(p => p.name === r.process)}
    {@const fields = formFields(proc)}
    {@const changed = changes(r)}
    {@const errs = errors[key] ?? {}}
    <section class="task" class:focus={focus === key} class:removed={r.removed} class:has-err={Object.keys(errs).length > 0}>
      <div class="t-head">
        <button class="t-toggle" on:click={() => toggle(key)} aria-expanded={open.has(key)} disabled={r.removed}>
          <svg class="caret" class:on={open.has(key) && !r.removed} width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"><path d="M9 6l6 6-6 6"/></svg>
          <span class="t-key mono">{key}</span>
          {#if summary(r)}<span class="t-sum" class:t-new={!r.declared} class:t-changed={changed.length > 0}>{summary(r)}</span>{/if}
          {#if Object.keys(errs).length}<span class="t-sum t-bad">fix {Object.keys(errs).length} field{Object.keys(errs).length === 1 ? '' : 's'}</span>{/if}
        </button>
        <button class="btn small ghost" on:click={() => remove(i)}>{r.removed ? 'Keep' : 'Remove'}</button>
      </div>
      {#if open.has(key) && !r.removed}
        <div class="t-body">
          {#if !proc}
            <div class="alert warn">No process named <span class="mono">{r.process}</span> is registered on this engine.</div>
          {:else if fields.length === 0}
            <div class="muted none">No params.</div>
          {/if}
          {#key r.epoch}
            {#each fields as f (f.key)}
              {@const id = `stk-${key}-${f.key}`.replace(/[^\w-]/g, '_')}
              <div class="fg">
                <div class="f-row">
                  <FieldLabel field={f} {id} />
                  {#if changed.includes(f.key)}
                    <span class="was">was <span class="mono">{JSON.stringify(r.declared?.[f.key] ?? null)}</span></span>
                    <button class="link revert" on:click={() => revert(i, f.key)}>Revert</button>
                  {/if}
                </div>
                <FieldInput
                  field={f}
                  {id}
                  invalid={!!errs[f.key]}
                  value={r.values[f.key]}
                  bind:incomplete={incomplete[`${key}:${f.key}`]}
                  on:change={e => setValue(i, f.key, e.detail)}
                />
                {#if errs[f.key]}<div class="ferr">{errs[f.key]}</div>{/if}
              </div>
            {/each}
          {/key}
        </div>
      {/if}
    </section>
  {/each}

  {#if adding}
    <section class="task add">
      <div class="fg">
        <span class="fl">Process</span>
        <div class="procs" role="radiogroup" aria-label="Process">
          {#each procs as p (p.name)}
            <button class="chip pick" class:on={addProcess === p.name} role="radio" aria-checked={addProcess === p.name} on:click={() => { addProcess = p.name }}>{p.name}</button>
          {/each}
        </div>
      </div>
      <div class="fg">
        <label class="fl" for="stk-add-id">Task id <span class="fl-hint">names this task, e.g. btc</span></label>
        <input id="stk-add-id" class="fi mono" bind:value={addId} autocomplete="off" on:keydown={e => e.key === 'Enter' && add()} />
      </div>
      {#if addErr}<div class="ferr">{addErr}</div>{/if}
      <div class="add-foot">
        <button class="btn" on:click={() => { adding = false; addErr = '' }}>Cancel</button>
        <button class="btn" on:click={add}>Add {addProcess && addId.trim() ? `${addProcess}/${addId.trim()}` : 'task'}</button>
      </div>
    </section>
  {:else}
    <button class="btn add-btn" on:click={() => { adding = true }}>
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
      Add task
    </button>
  {/if}
</div>

<style>
  .editor { display: flex; flex-direction: column; gap: var(--s2); }
  .task { border: 1px solid var(--border); border-radius: var(--r); background: var(--surface); }
  .task.has-err { border-color: color-mix(in srgb, var(--red) 50%, transparent); }
  .task.focus { border-color: var(--blue); }
  .task.removed .t-key { text-decoration: line-through; color: var(--text-3); }
  .t-head { display: flex; align-items: center; gap: var(--s2); padding-right: var(--s2); }
  .t-toggle {
    flex: 1; min-width: 0; min-height: 40px; display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap;
    padding: var(--s2) var(--s3); background: none; border: none; color: var(--text); cursor: pointer; text-align: left;
  }
  .t-toggle:disabled { cursor: default; }
  .caret { color: var(--text-3); transition: transform .12s; flex-shrink: 0; }
  .caret.on { transform: rotate(90deg); }
  .t-key { font-size: var(--fs-md); font-weight: 600; overflow-wrap: anywhere; }
  .t-sum { font-size: var(--fs-sm); color: var(--text-3); }
  .t-new { color: var(--green); }
  .t-changed { color: var(--blue); }
  .t-bad { color: var(--red); }
  .t-body {
    padding: var(--s3) var(--s3) var(--s1) calc(var(--s3) + 18px); border-top: 1px solid var(--border);
    display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); column-gap: var(--s4);
  }
  .t-body > :global(.alert), .t-body > .none { grid-column: 1 / -1; }
  .none { font-size: var(--fs-sm); padding-bottom: var(--s3); }
  .f-row { display: flex; align-items: baseline; gap: var(--s2); flex-wrap: wrap; }
  .f-row :global(.fl) { margin-bottom: 6px; }
  .was { font-size: var(--fs-sm); color: var(--text-3); }
  .revert { font-size: var(--fs-sm); color: var(--blue); }

  .add { padding: var(--s3); }
  .procs { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .pick { height: 30px; padding: 0 var(--s3); font-size: var(--fs-sm); }
  .pick.on { background: var(--accent-dim); color: var(--text); border-color: var(--accent-line); }
  .add-foot { display: flex; justify-content: flex-end; gap: var(--s2); }
  .add-btn { align-self: flex-start; }

  @media (max-width: 720px) {
    .t-body { padding-left: var(--s3); }
    .pick { height: 40px; }
    .add-btn { height: 40px; }
  }
</style>
