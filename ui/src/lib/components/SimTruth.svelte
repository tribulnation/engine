<!-- Sim page, Truth tab: per market the venue's position, orders and fills next to what the tasks believe; per account its pool. -->
<script lang="ts">
  import { liveTasks, selectTask, taskStates } from '$lib/stores'
  import { dec, fmtAt, fmtPrice, sideWord, simEvents, simState } from '$lib/sim'
  import type { BeliefData, BeliefOrder, FillData, MarketData, OrderData, Side } from '$lib/sim'
  import KillMenu from './KillMenu.svelte'

  /** A row of the orders table: the venue's order and the believed one, joined by id. */
  type Row = {
    id: string | null
    side: Side
    price: string
    venue: OrderData | null
    belief: (BeliefOrder & { task: string }) | null
  }

  let killing: { id: string, x: number, y: number } | null = null

  $: markets = $simState?.markets ?? []
  $: accounts = $simState?.accounts ?? []
  $: beliefs = $simState?.beliefs ?? []
  $: running = new Set($liveTasks.filter(t => t.status === 'running').map(t => t.key))

  function rows(m: MarketData, bs: BeliefData[]): Row[] {
    const believed = bs.flatMap(b => (b.orders ?? []).map(o => ({ ...o, task: b.task })))
    const out: Row[] = m.orders.map(o => ({
      id: o.id, side: o.side, price: o.price, venue: o, belief: believed.find(b => b.id === o.id) ?? null,
    }))
    for (const b of believed) {
      if (b.id === null || !m.orders.some(o => o.id === b.id)) out.push({ id: b.id, side: b.side, price: b.price, venue: null, belief: b })
    }
    return out
  }

  function fills(market: string, events: typeof $simEvents): FillData[] {
    const out: FillData[] = []
    for (let i = events.length - 1; i >= 0 && out.length < 10; i--) {
      const e = events[i]
      if (e.type === 'fill' && e.market === market) out.push(e)
    }
    return out
  }

  /** A State value, short: `{buy, sell}` as `buy x · sell y`, other objects as JSON. */
  function raw(v: unknown): string {
    if (v === undefined) return '—'
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
      const entries = Object.entries(v)
      if (entries.every(([, x]) => x === null || typeof x !== 'object')) return entries.map(([k, x]) => `${k} ${x}`).join(' · ') || '{}'
    }
    return typeof v === 'string' ? v : JSON.stringify(v)
  }

  function state(states: typeof $taskStates, task: string, name: string): unknown {
    return states[task]?.values[name]?.value
  }

  /** The task whose id is the account and that has a `free` or `held` State (its Account), if any runs. */
  function accountTask(states: typeof $taskStates, account: string): string | null {
    const has = (k: string) => 'free' in states[k].values || 'held' in states[k].values
    return Object.keys(states).find(k => k.slice(k.indexOf('/') + 1) === account && has(k)) ?? null
  }

  function agreeChip(b: BeliefData): { cls: string, text: string } {
    if (b.ready === false) return { cls: '', text: 'not ready' }
    if (b.position_agrees === false || b.orders_agree === false) {
      return { cls: 'c-red', text: `differs${b.disagreeing_for !== null ? ` ${b.disagreeing_for.toFixed(1)} s` : ''}` }
    }
    if (b.position_agrees === null && b.orders_agree === null) return { cls: '', text: 'skipped' }
    return { cls: 'c-green', text: '✓ agrees' }
  }

  function openKill(e: MouseEvent, task: string) {
    e.stopPropagation()
    killing = { id: task, x: e.clientX, y: e.clientY }
  }
</script>

{#each markets as m (m.id)}
  {@const bs = beliefs.filter(b => b.market === m.id)}
  {@const rs = rows(m, bs)}
  {@const fs = fills(m.id, $simEvents)}
  <section class="card">
    <header class="hdr">
      <span class="mono m-id">{m.id}</span>
      <span class="kv"><span class="label">venue position</span> <span class="mono big">{dec(m.position)}</span></span>
      <span class="kv"><span class="label">entry</span> <span class="mono">{Number(m.entry) ? fmtPrice(m.entry, m.tick_size) : '—'}</span></span>
    </header>

    <div class="block">
      {#if bs.length}
        <table class="table beliefs">
          <thead><tr><th>believer</th><th>position</th><th>vs venue</th><th>ready</th><th>inflight</th><th>room</th><th></th></tr></thead>
          <tbody>
            {#each bs as b (b.task)}
              {@const chip = agreeChip(b)}
              <tr>
                <td><button class="link mono" on:click={() => selectTask(b.task)} title="Open the task">{b.task}</button></td>
                <td class="mono" class:bad={b.position_agrees === false}>{dec(b.position)}</td>
                <td>
                  <span class="chip {chip.cls}">{chip.text}</span>
                  {#if b.orders_agree === false}
                    <span class="sub">orders: {b.missing.length} stray, {b.unknown.length} unknown</span>
                  {/if}
                </td>
                <td class="mono">{b.ready === null ? '—' : b.ready ? 'yes' : 'no'}</td>
                <td class="mono">{raw(state($taskStates, b.task, 'inflight'))}</td>
                <td class="mono">{raw(state($taskStates, b.task, 'room'))}</td>
                <td>
                  {#if running.has(b.task)}
                    <button class="btn small danger" on:click={e => openKill(e, b.task)} title="Kill {b.task}…">Kill…</button>
                  {/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      {:else}
        <div class="none">No task believes anything about this market (none has its id and a <span class="mono">position</span> or <span class="mono">orders</span> State).</div>
      {/if}
    </div>

    <div class="block">
      <div class="label">Orders</div>
      {#if rs.length}
        <div class="scroll">
          <table class="table orders">
            <thead><tr><th>id</th><th>side</th><th>price</th><th>remaining</th><th>owner</th><th>status</th><th></th></tr></thead>
            <tbody>
              {#each rs as r, i (r.id ?? `pending-${i}`)}
                <tr class:stray={!r.belief} class:unknown={!r.venue}>
                  <td class="mono">{r.id ?? '—'}</td>
                  <td class="mono" class:buy={r.side === 1} class:sell={r.side === -1}>{sideWord(r.side)}</td>
                  <td class="mono">{fmtPrice(r.price, m.tick_size)}</td>
                  <td class="mono">{r.venue ? `${dec(r.venue.remaining)} / ${dec(r.venue.qty)}` : '—'}</td>
                  <td class="mono">{r.belief?.owner ?? '—'}</td>
                  <td class="mono">{r.belief?.status ?? '—'}</td>
                  <td>
                    {#if !r.belief}
                      <span class="chip c-red" title="On the venue, but no believer lists it">stray</span>
                    {:else if !r.venue}
                      <span class="chip c-yellow" title="Believed, but not on the venue: normal for a moment while uncertain or reserved">not on venue</span>
                    {/if}
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {:else}
        <div class="none">No resting orders, none believed.</div>
      {/if}
    </div>

    <div class="block">
      <div class="label">Fills</div>
      {#if fs.length}
        <div class="scroll">
          <table class="table fills">
            <thead><tr><th>time</th><th>side</th><th>qty</th><th>price</th><th></th><th>position after</th></tr></thead>
            <tbody>
              {#each fs as f (f.seq)}
                <tr>
                  <td class="mono">{fmtAt(f.at)}</td>
                  <td class="mono" class:buy={f.side === 1} class:sell={f.side === -1}>{sideWord(f.side)}</td>
                  <td class="mono">{dec(f.qty)}</td>
                  <td class="mono">{fmtPrice(f.price, m.tick_size)}</td>
                  <td><span class="chip" class:c-green={f.maker} class:c-cyan={!f.maker}>{f.maker ? 'maker' : 'taker'}</span></td>
                  <td class="mono">{dec(f.position)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {:else}
        <div class="none">No fills seen yet.</div>
      {/if}
    </div>
  </section>
{/each}

{#if accounts.length}
  <section class="card">
    <header class="hdr"><span class="label">Accounts</span></header>
    <div class="block scroll">
      <table class="table">
        <thead><tr><th>account</th><th>equity</th><th>free</th><th>margin</th><th>task</th><th>free (task)</th><th>held (task)</th></tr></thead>
        <tbody>
          {#each accounts as a (a.id)}
            {@const t = accountTask($taskStates, a.id)}
            <tr>
              <td class="mono">{a.id} <span class="sub">{a.venue_id}</span></td>
              <td class="mono">{a.equity} {a.quote}</td>
              <td class="mono">{a.free}</td>
              <td class="mono">{a.margin}</td>
              <td class="mono">{#if t}<button class="link" on:click={() => t && selectTask(t)}>{t}</button>{:else}—{/if}</td>
              <td class="mono">{t ? raw(state($taskStates, t, 'free')) : '—'}</td>
              <td class="mono">{t ? raw(state($taskStates, t, 'held')) : '—'}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>
{/if}

{#if killing}
  <KillMenu task={killing.id} x={killing.x} y={killing.y} on:close={() => { killing = null }} />
{/if}

<style>
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: var(--r); margin-bottom: var(--s4); }
  .hdr { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--s1) var(--s4); padding: var(--s3) var(--s4); border-bottom: 1px solid var(--border); }
  .m-id { font-weight: 600; font-size: var(--fs-md); }
  .kv { font-size: var(--fs-sm); display: inline-flex; gap: 6px; align-items: baseline; }
  .big { font-size: var(--fs-lg); font-weight: 600; }
  .block { padding: var(--s2) var(--s4) var(--s3); display: flex; flex-direction: column; gap: var(--s1); }
  .block + .block { border-top: 1px solid var(--border); }
  .scroll { overflow-x: auto; }
  .none { font-size: var(--fs-sm); color: var(--text-3); }
  .sub { font-size: var(--fs-label); color: var(--text-3); margin-left: var(--s1); }
  .table td { vertical-align: middle; white-space: nowrap; }
  .bad { color: var(--red); font-weight: 600; }
  .buy { color: var(--green); }
  .sell { color: var(--red); }
  tr.stray td { background: var(--red-dim); }
  tr.unknown td { background: var(--yellow-dim); }

  @media (max-width: 720px) {
    .hdr, .block { padding-left: var(--s3); padding-right: var(--s3); }
    .beliefs { display: block; overflow-x: auto; }
  }
</style>
