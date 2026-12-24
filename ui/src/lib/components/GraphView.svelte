<!-- The Requirements tab: what requires what, between live tasks (the tasks their requirements resolve to) or between
     processes (`?graph=types`, from their declarations). The graph holds only what a requirement links; what is on
     its own is behind one row under it (`?alone=1`). A node opens its page. What the edges are labelled with is a
     choice (`?labels=`): the requirement's name, that and what is used of it, or nothing. -->
<script lang="ts">
  import { taskMark } from '$lib/derive'
  import type { Mark as MarkOf } from '$lib/derive'
  import { instanceGraph, layout, linked, nameLines, typeGraph } from '$lib/graph'
  import type { Graph, GraphNode, LabelMode, Layout, PlacedNode, Size } from '$lib/graph'
  import { procs, tasks } from '$lib/live'
  import { processMark } from '$lib/pages/processes/process'
  import { processHref, taskHref } from '$lib/routes'
  import { histTasks, liveTasks, loaded, processes } from '$lib/stores'
  import Empty from '$lib/ui/Empty.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import Menu from '$lib/ui/Menu.svelte'
  import SegmentedFilter from '$lib/ui/SegmentedFilter.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { phone } from '$lib/ui/motion'
  import { queryParam } from '$lib/url'
  import GraphCanvas from './GraphCanvas.svelte'

  const NODE_WIDTH = 190
  /** A node's text column: the node less its padding and its mark */
  const INNER = NODE_WIDTH - 46
  const NAME_FONT = 12.5

  const which = queryParam('graph', 'instances', ['instances', 'types'])
  const alone = queryParam('alone', '', ['', '1'])
  const labels = queryParam('labels', 'names', ['names', 'uses', 'none'])
  const LABELS: Record<LabelMode, string> = { names: 'names', uses: 'names and uses', none: 'none' }
  const MODES: LabelMode[] = ['names', 'uses', 'none']
  const pickLabels = (id: string) => labels.set(MODES.find(m => m === id) ?? 'names')

  $: types = $which === 'types'
  $: noun = types ? 'process' : 'task'
  $: full = types ? typeGraph($processes) : instanceGraph($liveTasks, $processes, $histTasks)
  $: parts = linked(full)
  /** An older manager: tasks whose process requires others, and none says which tasks those are. */
  $: unwired = !types && $liveTasks.every(t => t.targets === undefined)
    && $liveTasks.some(t => $procs.get(t.process)?.declaration.requires.length)

  $: byKey = new Map($tasks.map(t => [t.key, t]))
  /** A node's mark: a task's own, a process's from its tasks; a ring for a required task that is not there. */
  $: markOf = (n: GraphNode): MarkOf => {
    if (types) return processMark($tasks, n.id)
    const t = byKey.get(n.id)
    return t ? taskMark(t, $procs.get(t.process)) : { kind: 'stop', label: 'not running' }
  }

  // A node is as wide as every other and as tall as its name needs: a long id wraps instead of being cut.
  const sizeOf = (n: GraphNode): Size => ({ width: NODE_WIDTH, height: Math.max(phone() ? 40 : 0, 19 + 17 * nameLines(n.id, INNER, NAME_FONT)) })

  /** The width the view has, once it is on the page */
  let width = 0
  /** Whether the ranks run across the page; decided when a graph first has something to draw, never under the reader */
  let across = false
  // Tasks arrive again with every poll; the layout is redone only when the graph is another one.
  let placed: Layout = layout({ nodes: [], edges: [] }, sizeOf)
  let drawn = ''
  let view = ''
  $: mode = $labels
  $: draw(parts.graph, types, width, mode)
  function draw(g: Graph, ofTypes: boolean, w: number, mode: LabelMode) {
    const key = g.nodes.length && w ? String(ofTypes) : ''
    if (key && view !== key) {
      view = key
      // Whichever way shows the graph larger in the room the canvas can have; down the page when it is a tie.
      const room = { width: w, height: Math.max(240, innerHeight - (phone() ? 330 : 300)) }
      const scale = (l: Layout) => Math.min(room.width / l.width, room.height / l.height)
      across = scale(layout(g, sizeOf, true)) > scale(layout(g, sizeOf))
    }
    const sig = JSON.stringify([across, ofTypes, mode, g.nodes.map(n => n.id), g.edges.map(e => [e.from, e.to, e.name, e.optional, e.uses])])
    if (sig === drawn) return
    drawn = sig
    placed = layout(g, sizeOf, across, mode)
  }

  $: hrefOf = (n: PlacedNode | GraphNode): string | null => types ? processHref(n.id) : n.status === 'missing' ? null : taskHref(n.id)
  $: nameOf = (n: PlacedNode): string => `${n.id}, ${markOf(n).label}`
  const cut = (id: string) => id.indexOf('/') + 1
</script>

<div class="measure" bind:clientWidth={width}></div>

<div class="tools">
  <SegmentedFilter
    options={[{ id: 'instances', label: 'Tasks' }, { id: 'types', label: 'Processes' }]}
    bind:value={$which} label="Requirements between"
  />
  {#if placed.edges.length}
    <Menu
      text="Labels: {LABELS[mode]}" label="What the edges are labelled with"
      items={MODES.map(id => ({ id, label: LABELS[id], checked: mode === id }))} on:select={e => pickLabels(e.detail)}
    />
  {/if}
</div>

{#if !$loaded}
  <Skeleton rows={5} label="Loading the requirements" />
{:else if types && $processes.length === 0}
  <Empty title="No process is registered" icon="cube" />
{:else if !types && $liveTasks.length === 0}
  <Empty title="No task is running" icon="tree-structure" />
{:else}
  {#if unwired}
    <p class="note">This engine does not say which task each requirement resolves to.</p>
  {/if}
  {#if placed.nodes.length}
    <div class="frame" style:--need="{Math.round(placed.height) + 80}px">
      {#key types}
        <GraphCanvas layout={placed} label="Requirements between {types ? 'processes' : 'live tasks'}" href={hrefOf} name={nameOf} let:node={n}>
          <span class="n"><Mark {...markOf(n)} /><span class="n-name"><span class="p">{n.id.slice(0, cut(n.id))}</span>{n.id.slice(cut(n.id))}</span></span>
        </GraphCanvas>
      {/key}
    </div>
  {:else}
    <Empty title="No {noun} requires another" icon="tree-structure" />
  {/if}

  {#if parts.alone.length}
    <List label="{types ? 'Processes' : 'Tasks'} on their own" solo>
      <li>
        <button type="button" class="row more" aria-expanded={$alone === '1'} on:click={() => { $alone = $alone ? '' : '1' }}>
          <svg class="caret" class:open={$alone === '1'} viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>
          <span>{parts.alone.length} on {parts.alone.length === 1 ? 'its' : 'their'} own</span>
        </button>
      </li>
      {#if $alone === '1'}
        {#each parts.alone as n (n.id)}
          <li>
            <a class="row" href={hrefOf(n)}>
              <Mark {...markOf(n)} />
              <span class="name"><span class="p">{n.id.slice(0, cut(n.id))}</span>{n.id.slice(cut(n.id))}</span>
            </a>
          </li>
        {/each}
      {/if}
    </List>
  {/if}
{/if}

<style>
  .measure { height: 0; }
  .tools { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 16px; }
  .note { font-size: 12.5px; color: var(--muted); margin-bottom: 12px; }
  /* The canvas is as tall as its graph needs, up to what the window has left. */
  .frame { position: relative; height: clamp(240px, var(--need), calc(100dvh - 300px)); min-width: 0; margin-bottom: 16px; }

  /* inside a node: the canvas draws the box */
  .n { display: flex; align-items: flex-start; gap: 8px; padding: 9px 10px 0; }
  .n :global(.mark) { margin-top: 1px; }
  .n-name { font-family: var(--font-data); font-size: 12.5px; font-weight: 600; line-height: 17px; color: var(--text); word-break: break-all; min-width: 0; }
  .n-name .p { font-weight: 400; color: var(--muted); }

  .caret { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  .caret.open { transform: rotate(90deg); }

  @media (max-width: 768px) {
    .tools :global(.sf) { flex: 1 1 0; width: auto; min-width: 0; }
    .frame { height: max(320px, min(var(--need), calc(100dvh - 330px))); }
  }
</style>
