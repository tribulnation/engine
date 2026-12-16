<!-- The Graph page: the process-type graph from the process classes' declarations, and live tasks wired by their targets. -->
<script lang="ts">
  import { processes, liveTasks, taskStates, loaded, graphTab, mock, selectTask } from '$lib/stores'
  import type { GraphTab } from '$lib/stores'
  import { flagsOf, instanceGraph, layout, typeGraph, usesOf } from '$lib/graph'
  import type { GraphNode, LabelMode, PlacedNode, Size } from '$lib/graph'
  import type { HandlerDecl, LoopDecl, Process, RpcDecl, StateValue } from '$lib/types'
  import { fmtDefault, fmtRestart, fmtTime } from '$lib/utils'
  import { simEnabled } from '$lib/sim'
  import GraphCanvas from './GraphCanvas.svelte'
  import KillMenu from './KillMenu.svelte'
  import Markdown from './Markdown.svelte'

  const TABS: { id: GraphTab, label: string }[] = [
    { id: 'types', label: 'Types' },
    { id: 'instances', label: 'Instances' },
  ]
  const LABELS: { id: LabelMode, label: string }[] = [
    { id: 'uses', label: 'Requirements and uses' },
    { id: 'names', label: 'Requirement names' },
    { id: 'none', label: 'No labels' },
  ]

  /** Labels per tab: every task of a `require_all` repeats its uses, so instances start with names. */
  let labels: Record<GraphTab, LabelMode> = { types: 'uses', instances: 'names' }
  let selectedType: string | null = null
  /** The task whose kill menu is open, and where */
  let killing: { id: string, x: number, y: number } | null = null

  const typeSize = (): Size => ({ width: 220, height: 80 })
  const taskSize = (n: GraphNode): Size => ({ width: 240, height: n.rows.length ? 54 + (n.rows.length - 1) * 16 + 12 : 46 })

  $: types = layout(typeGraph($processes), typeSize, labels.types)
  $: instances = layout(instanceGraph($liveTasks, $processes), taskSize, labels.instances)
  $: proc = $processes.find(p => p.name === selectedType) ?? null
  $: unwired = $liveTasks.length > 0 && $liveTasks.every(t => t.targets === undefined)

  $: typeRows = (n: PlacedNode): [string, string][] => {
    const live = $liveTasks.filter(t => t.process === n.id).length
    return [...n.rows.map((r): [string, string] => ['', r]), ['', live ? `${live} live` : 'no live task']]
  }

  /** A JSON value short enough for a node row: times as clock times, small objects as `k v · k v`, the rest counted. */
  function compact(x: unknown): string {
    if (typeof x === 'string') return /^\d{4}-\d\d-\d\dT\d\d:\d\d/.test(x) ? fmtTime(x) : x
    if (Array.isArray(x)) return x.length === 1 ? '1 item' : `${x.length} items`
    if (x !== null && typeof x === 'object') {
      const entries = Object.entries(x)
      if (entries.length === 1) return compact(entries[0][1])
      if (entries.every(([, v]) => v === null || typeof v !== 'object')) return entries.map(([k, v]) => `${k} ${compact(v)}`).join(' · ')
      return `${entries.length} entries`
    }
    return JSON.stringify(x)
  }

  function short(v: StateValue | undefined): string {
    return !v ? '—' : v.truncated ? String(v.value) : compact(v.value)
  }

  $: taskRows = (n: PlacedNode): [string, string][] => n.rows.map(name => [name, short($taskStates[n.id]?.values[name])])

  function pickType(e: CustomEvent<string>) {
    selectedType = selectedType === e.detail ? null : e.detail
  }

  /** Docstrings are hard-wrapped: join lines within a paragraph, keep blank lines and list items. */
  function unwrap(doc: string): string {
    return doc.replace(/([^\n])\n(?!\n|\s*(?:[-*]|\d+\.)\s)/g, '$1 ')
  }

  function fmtValue(v: unknown): string {
    return typeof v === 'string' && /^[A-Z]\w*\(\)$/.test(v) ? v : fmtDefault(v)
  }

  function fmtRpc(r: RpcDecl): string {
    const first = r.args.findIndex(a => a.keyword)
    const args = r.args.map(a => `${a.name}: ${a.type}${a.default !== undefined ? ` = ${fmtValue(a.default)}` : ''}`)
    if (first >= 0) args.splice(first, 0, '*')
    return `${r.name}(${args.join(', ')})${r.returns ? ` -> ${r.returns}` : ''}`
  }

  function fmtLoop(l: LoopDecl): string {
    const every = l.every === null ? '' : typeof l.every === 'number' ? ` every ${l.every}s` : ` every ${l.every}`
    const wake = l.wake.length ? ` · wake on ${l.wake.map(w => `${w.require}.${w.member}`).join(', ')}` : ''
    return `${l.name}${every}${wake}`
  }

  function fmtHandler(h: HandlerDecl): string {
    const opts = h.kind === 'stream' ? ` (queue_size=${h.queue ?? 1000}, overflow='${h.overflow ?? 'fail'}')` : ''
    return `${h.name} ← ${h.source.require}.${h.source.member}${opts}`
  }

  function handlerHint(h: HandlerDecl): string {
    const each = h.kind === 'stream' ? 'every item, in order' : 'latest value wins'
    return h.all ? `${each}; per task of the requirement` : each
  }

  function tasksOf(p: Process) {
    return $liveTasks.filter(t => t.process === p.name)
  }
</script>

<div class="graph">
  <div class="top">
    <div class="page-hdr">
      <span class="page-title">Graph</span>
      <span class="page-sub">
        {$graphTab === 'types' ? 'Process types and what each requires, from their declarations' : 'Live tasks and the tasks their requirements resolve to'}
      </span>
    </div>
    {#if $mock}
      <div class="alert warn note">Fixture data (<span class="mono">?mock=1</span>): synthetic processes and tasks, not a manager.</div>
    {/if}
  </div>

  <div class="tabs" role="tablist">
    {#each TABS as t (t.id)}
      <button class="tab" class:on={$graphTab === t.id} role="tab" aria-selected={$graphTab === t.id} on:click={() => graphTab.set(t.id)}>
        {t.label}
        {#if $loaded}<span class="count">{t.id === 'types' ? $processes.length : $liveTasks.length}</span>{/if}
      </button>
    {/each}
    <div class="spacer"></div>
    <label class="lbl-pick">
      <span class="label">Edge labels</span>
      <select class="fs small" bind:value={labels[$graphTab]}>
        {#each LABELS as l (l.id)}<option value={l.id}>{l.label}</option>{/each}
      </select>
    </label>
  </div>

  {#if !$loaded}
    <div class="empty"><div class="empty-title">Loading…</div></div>
  {:else if $graphTab === 'types'}
    {#if $processes.length === 0}
      <div class="empty">
        <div class="empty-title">No processes registered</div>
        <div class="empty-hint">List them under <span class="mono">processes</span> in engine.toml.</div>
      </div>
    {:else}
      <div class="body">
        <GraphCanvas layout={types} selected={selectedType} rows={typeRows} on:select={pickType} />
        {#if proc}
          {@const decl = proc.declaration}
          <aside class="details">
            <header class="d-hdr">
              <div class="d-name-row">
                <h3 class="d-name mono">{proc.name}</h3>
                <button class="btn ghost icon small" on:click={() => { selectedType = null }} aria-label="Close" title="Close">✕</button>
              </div>
              <div class="d-origin mono">{decl.type} · {decl.target}</div>
              <div class="d-origin mono">{decl.file ?? 'outside the config directory'}{decl.file ? `:${decl.line}` : ''}{#if decl.id} · task_id() = {decl.id}{/if}</div>
              {#if decl.doc ?? proc.description}
                <div class="doc"><Markdown content={unwrap(decl.doc ?? proc.description ?? '')} /></div>
              {/if}
              {#if tasksOf(proc).length}
                <div class="chips live">
                  {#each tasksOf(proc) as t (t.key)}
                    <button class="chip" on:click={() => selectTask(t.key)} title="{t.key}: {t.status}"><span class="dot st-{t.status}"></span>{t.id}</button>
                  {/each}
                </div>
              {/if}
            </header>

            <section class="sec">
              <div class="label">Lifecycle</div>
              <div class="item"><div class="sig mono">restart <span class="dflt">{fmtRestart(decl.restart)}</span></div></div>
              {#if decl.setup}
                <div class="item">
                  <div class="sig mono">setup()</div>
                  <div class="doc"><Markdown content={unwrap(decl.setup)} /></div>
                </div>
              {/if}
              {#if decl.shutdown}
                <div class="item">
                  <div class="sig mono">shutdown(reason)</div>
                  <div class="doc"><Markdown content={unwrap(decl.shutdown)} /></div>
                </div>
              {/if}
              {#if decl.colocation.length}
                <div class="item">
                  <div class="sig mono">colocated with</div>
                  <div class="chips">
                    {#each decl.colocation as name (name)}<button class="chip c-purple" on:click={() => { selectedType = name }}>{name}</button>{/each}
                  </div>
                </div>
              {/if}
            </section>

            {#if decl.params.length}
              <section class="sec">
                <div class="label">Params</div>
                {#each decl.params as p (p.name)}
                  <div class="item">
                    <div class="sig mono">
                      {p.name}{#if p.required}<span class="req" title="required">*</span>{/if}: <span class="ty">{p.type}</span>{#if !p.required}<span class="dflt"> = {fmtValue(p.default)}</span>{/if}
                    </div>
                    {#if p.doc}<div class="doc"><Markdown content={unwrap(p.doc)} /></div>{/if}
                  </div>
                {/each}
              </section>
            {/if}

            {#if decl.requires.length}
              <section class="sec">
                <div class="label">Requires</div>
                {#each decl.requires as r (r.name)}
                  <div class="item">
                    <div class="sig mono">
                      {r.name}: <button class="link ty" on:click={() => { selectedType = r.process }}>{r.type}{r.all ? '[]' : ''}</button>
                      <span class="dflt">= {r.key}</span>
                    </div>
                    <div class="chips">
                      {#each flagsOf(r) as f (f)}<span class="chip c-purple">{f}</span>{/each}
                      {#each usesOf(decl, r) as u (u)}<span class="chip">{u}</span>{/each}
                    </div>
                    {#if r.doc}<div class="doc"><Markdown content={unwrap(r.doc)} /></div>{/if}
                  </div>
                {/each}
              </section>
            {/if}

            {#if decl.states.length || decl.streams.length}
              <section class="sec">
                <div class="label">States and streams</div>
                {#each decl.states as s (s.name)}
                  <div class="item">
                    <div class="sig mono">
                      <span class="chip" class:c-blue={s.ui} title={s.ui ? 'Shown live on its tasks' : 'Hidden from the dashboard (ui=False)'}>{s.derived ? 'derived' : 'state'}</span>
                      {s.name}: <span class="ty">{s.type}</span>{#if !s.derived}<span class="dflt"> = {fmtValue(s.default)}</span>{/if}
                    </div>
                    {#if s.doc}<div class="doc"><Markdown content={unwrap(s.doc)} /></div>{/if}
                  </div>
                {/each}
                {#each decl.streams as s (s.name)}
                  <div class="item">
                    <div class="sig mono"><span class="chip c-cyan">stream</span> {s.name}: <span class="ty">{s.type}</span></div>
                    {#if s.doc}<div class="doc"><Markdown content={unwrap(s.doc)} /></div>{/if}
                  </div>
                {/each}
              </section>
            {/if}

            {#if decl.rpcs.length}
              <section class="sec">
                <div class="label">RPCs</div>
                {#each decl.rpcs as r (r.name)}
                  <div class="item">
                    <div class="sig mono">{fmtRpc(r)} <span class="dflt">· {r.timeout}s</span></div>
                    {#if r.doc}<div class="doc"><Markdown content={unwrap(r.doc)} /></div>{/if}
                  </div>
                {/each}
              </section>
            {/if}

            {#if decl.loops.length || decl.handlers.length}
              <section class="sec">
                <div class="label">Loops and handlers</div>
                {#each decl.loops as l (l.name)}
                  <div class="item">
                    <div class="sig mono"><span class="chip c-yellow">loop</span> {fmtLoop(l)}</div>
                    {#if l.doc}<div class="doc"><Markdown content={unwrap(l.doc)} /></div>{/if}
                  </div>
                {/each}
                {#each decl.handlers as h (h.name)}
                  <div class="item">
                    <div class="sig mono"><span class="chip c-green" title={handlerHint(h)}>{h.kind}</span> {fmtHandler(h)}</div>
                    {#if h.doc}<div class="doc"><Markdown content={unwrap(h.doc)} /></div>{/if}
                  </div>
                {/each}
              </section>
            {/if}
          </aside>
        {/if}
      </div>
    {/if}
  {:else if $liveTasks.length === 0}
    <div class="empty">
      <div class="empty-title">No live tasks</div>
      <div class="empty-hint">Start tasks from the Tasks or Processes page; they appear here with their wiring and States.</div>
    </div>
  {:else}
    {#if unwired}
      <div class="hint">The manager sends no task targets, so tasks are shown without their wiring.</div>
    {/if}
    <div class="body">
      <GraphCanvas
        layout={instances}
        rows={taskRows}
        selectable={n => n.status !== 'missing'}
        menu={n => $simEnabled && n.status === 'running'}
        on:select={e => selectTask(e.detail)}
        on:menu={e => { killing = e.detail }}
      />
    </div>
  {/if}
</div>

{#if killing && $simEnabled}
  <KillMenu task={killing.id} x={killing.x} y={killing.y} on:close={() => { killing = null }} />
{/if}

<style>
  .graph { flex: 1; display: flex; flex-direction: column; min-height: 0; }
  .top { padding: var(--s5) var(--pad-x) 0; }
  .top .page-hdr { margin-bottom: var(--s2); }
  .note { margin-bottom: var(--s2); }

  .tabs {
    border-bottom: 1px solid var(--border); display: flex; align-items: center;
    padding: 0 var(--pad-x); gap: var(--s1); flex-shrink: 0;
  }
  .tab {
    padding: var(--s2) var(--s3); font-size: var(--fs-md); font-weight: 500; color: var(--text-2);
    background: none; border: none; cursor: pointer;
    border-bottom: 2px solid transparent; margin-bottom: -1px;
    display: flex; align-items: center; gap: 6px; white-space: nowrap;
  }
  .tab:hover { color: var(--text); }
  .tab.on { color: var(--text); border-bottom-color: var(--accent-line); }
  .lbl-pick { display: flex; align-items: center; gap: var(--s2); }
  .fs.small { height: 26px; width: auto; padding: 0 var(--s2); font-size: var(--fs-sm); }

  .hint { padding: var(--s2) var(--pad-x) 0; font-size: var(--fs-sm); color: var(--text-3); }
  .body { flex: 1; display: flex; min-height: 0; }

  .details {
    width: 400px; flex-shrink: 0; overflow-y: auto;
    border-left: 1px solid var(--border); background: var(--surface);
  }
  .d-hdr { padding: var(--s4); border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 4px; }
  .d-name-row { display: flex; align-items: center; justify-content: space-between; gap: var(--s2); }
  .d-name { font-size: 14px; font-weight: 600; overflow-wrap: anywhere; }
  .d-origin { font-size: var(--fs-label); color: var(--text-3); overflow-wrap: anywhere; }
  .live { margin-top: var(--s1); }
  .live .dot { width: 6px; height: 6px; }

  .sec { padding: var(--s3) var(--s4); border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: var(--s2); }
  .item { display: flex; flex-direction: column; gap: 3px; }
  .sig { font-size: var(--fs-sm); color: var(--text); overflow-wrap: anywhere; }
  .ty { color: var(--cyan); }
  .dflt { color: var(--text-3); }
  .req { color: var(--red); margin-left: 2px; }
  .doc { font-size: var(--fs-sm); color: var(--text-2); line-height: 1.55; }
  .none { font-size: var(--fs-sm); color: var(--text-3); }
  .chips { display: flex; flex-wrap: wrap; gap: var(--s1); }

  @media (max-width: 900px) {
    .body { flex-direction: column; }
    .details { width: auto; max-height: 50%; border-left: none; border-top: 1px solid var(--border); }
  }
  @media (max-width: 720px) {
    .lbl-pick .label { display: none; }
  }
</style>
