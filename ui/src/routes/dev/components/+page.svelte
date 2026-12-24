<!-- The shared pieces with sample content, to look at and to try with the keyboard while building a page.
     Dev server only (see +page.ts). The content is made up; nothing here calls the engine. -->
<script lang="ts">
  import Confirm from '$lib/ui/Confirm.svelte'
  import Dialog from '$lib/ui/Dialog.svelte'
  import Empty from '$lib/ui/Empty.svelte'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import Head from '$lib/ui/Head.svelte'
  import KeyValues from '$lib/ui/KeyValues.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import type { MarkKind } from '$lib/ui/Mark.svelte'
  import Menu from '$lib/ui/Menu.svelte'
  import type { MenuItem } from '$lib/ui/Menu.svelte'
  import RelTime from '$lib/ui/RelTime.svelte'
  import SearchField from '$lib/ui/SearchField.svelte'
  import SegmentedFilter from '$lib/ui/SegmentedFilter.svelte'
  import Sheet from '$lib/ui/Sheet.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import Table from '$lib/ui/Table.svelte'
  import Tabs from '$lib/ui/Tabs.svelte'
  import { flash } from '$lib/ui/motion'
  import { toast } from '$lib/ui/toast'
  import { taskHref } from '$lib/routes'

  const TABS = [{ id: 'log', label: 'Log' }, { id: 'state', label: 'State' }, { id: 'params', label: 'Params', count: 3 }]
  const SPANS = [{ id: 'live', label: 'Live' }, { id: '1h', label: '1h' }, { id: '24h', label: '24h' }]
  const ACTIONS: MenuItem[] = [
    { id: 'restart', label: 'Restart', icon: 'arrow-clockwise' },
    { id: 'edit', label: 'Edit params', icon: 'pencil-simple' },
    { id: 'locked', label: 'Detach from stack', icon: 'link', disabled: true },
    { id: 'stop', label: 'Stop', icon: 'stop-circle', danger: true, rule: true },
  ]
  const COLUMNS = [{ label: 'Name' }, { label: 'Figure', align: 'right' as const, width: '30%' }, { label: 'Actions', hidden: true, width: '96px' }]
  const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString()
  const ROWS: { key: string, kind: MarkKind, label: string, at: string, why?: string }[] = [
    { key: 'quote/btc', kind: 'run', label: 'running', at: ago(19 * 60) },
    { key: 'collector/a-very-long-task-id-that-has-to-wrap-on-a-phone-2026q4', kind: 'fail', label: 'failed', at: ago(3 * 3600), why: 'RuntimeError: the history is incomplete' },
    { key: 'watch/doge', kind: 'warn', label: 'waiting', at: ago(40) },
    { key: 'dca/eth', kind: 'stop', label: 'stopped', at: ago(2 * 86_400) },
  ]

  let tab = 'log'
  let span = 'live'
  let query = ''
  let picked = ''
  let figure = 61182.4
  let dialog = false
  let confirm = false
  let sheet = false
  let busy = false
  const cut = (key: string) => key.indexOf('/') + 1

  function stop() {
    busy = true
    setTimeout(() => {
      busy = false
      confirm = false
      toast('Stopped quote/btc', { undo: () => toast('Started quote/btc again') })
    }, 600)
  }
</script>

<svelte:head><title>Components · Engine</title></svelte:head>

<Head mark={{ kind: 'run', label: 'running' }}>
  <span class="p">quote/</span>btc
  <svelte:fragment slot="meta">Head: a mark, a name, one line, one or two things to do. Picked {picked || 'nothing'}.</svelte:fragment>
  <svelte:fragment slot="actions">
    <button class="btn" on:click={() => { confirm = true }}>Stop</button>
    <Menu items={ACTIONS} label="Task actions" on:select={e => { picked = e.detail }} />
  </svelte:fragment>
</Head>

<Tabs tabs={TABS} bind:value={tab} label="Sample sections" />
<div class="toolbar">
  <SearchField bind:value={query} main label="Filter the sample rows" />
  <SegmentedFilter options={SPANS} bind:value={span} label="Span" />
</div>

<List label="Sample tasks">
  {#each ROWS.filter(r => r.key.includes(query.trim())) as r (r.key)}
    <li>
      <a class="row" class:off={r.kind === 'stop'} href={taskHref(r.key)}>
        <Mark kind={r.kind} label={r.label} />
        <span class="name"><span class="p">{r.key.slice(0, cut(r.key))}</span>{r.key.slice(cut(r.key))}</span>
        <span class="of">a-stack</span>
        <span class="when"><RelTime at={r.at} /></span>
        {#if r.why}<span class="why bad">{r.why}</span>{/if}
      </a>
    </li>
  {/each}
</List>

<section>
  <KeyValues>
    <div><dt>restarts</dt><dd>always, after 5 s</dd></div>
    <div><dt>interval</dt><dd class="dflt">60 s</dd></div>
  </KeyValues>
</section>

<section>
  <Table columns={COLUMNS} label="Sample table">
    <tr class="row">
      <td class="c-what"><div class="ident">a table, for what has columns</div></td>
      <td class="c-side r"><span class="number" use:flash={figure}>{figure.toFixed(1)}<span class="number-unit">USD</span></span></td>
      <td class="act"><button class="btn small" on:click={() => { figure += 3.2 }}>Change</button></td>
    </tr>
  </Table>
</section>

<section class="three">
  <Empty title="No task matches “dogee”" icon="magnifying-glass">
    <svelte:fragment slot="actions"><button class="btn">Clear</button></svelte:fragment>
  </Empty>
  <Skeleton rows={4} label="Loading tasks" />
  <ErrorState title="Could not load the history" message="HTTP 503 from /api/stacks/doge-funding/audit" />
</section>

<section class="line">
  <button class="btn" on:click={() => { dialog = true }}>Dialog</button>
  <button class="btn" on:click={() => { sheet = true }}>Sheet</button>
  <button class="btn" on:click={() => toast('Copied the start command')}>Toast</button>
  <button class="btn" on:click={() => toast('Paused btc-recorders', { undo: () => toast('Resumed btc-recorders') })}>Toast with undo</button>
  <button class="btn" on:click={() => toast('Could not copy: the clipboard is blocked', { tone: 'bad' })}>Failure toast</button>
</section>

{#if dialog}
  <Dialog title="A dialog" on:close={() => { dialog = false }}>
    <p>Esc closes it; focus stays inside and returns to its button.</p>
    <svelte:fragment slot="footer"><button class="btn primary" on:click={() => { dialog = false }}>Done</button></svelte:fragment>
  </Dialog>
{/if}

{#if confirm}
  <Confirm title="Stop quote/btc?" verb="Stop" keep="Keep it running" danger {busy} on:confirm={stop} on:cancel={() => { confirm = false }}>
    Nothing restarts it until it is started again.
  </Confirm>
{/if}

{#if sheet}
  <Sheet label="Sample sheet" on:close={() => { sheet = false }}>
    <div class="sheet-demo">
      <p>A sheet rises from the bottom of a phone for a short list of choices.</p>
      <button class="btn" on:click={() => { sheet = false }}>Done</button>
    </div>
  </Sheet>
{/if}

<style>
  section { margin-top: 32px; }
  .toolbar { margin-bottom: 16px; }
  .line { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .three { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; align-items: start; }
  .sheet-demo { padding: 8px 16px 16px; display: grid; gap: 12px; }
  @media (max-width: 768px) {
    .three { grid-template-columns: 1fr; }
  }
</style>
