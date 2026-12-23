<!-- Sim, Truth: what the venue really holds, next to what the tasks believe. One row per market; "Details" opens its
     believers, orders and last fills in place (`?market=`). Then each account's pool. -->
<script lang="ts">
  import KillMenu from '$lib/components/KillMenu.svelte'
  import { PAGES, withQuery } from '$lib/routes'
  import { dec, fmtAt, readPrice, sideWord, simEvents, simState } from '$lib/sim'
  import type { BeliefData, BeliefOrder, EventData, FillData, MarketData, OrderData, Side } from '$lib/sim'
  import { liveTasks, taskStates } from '$lib/stores'
  import type { Tone } from '$lib/derive'
  import Empty from '$lib/ui/Empty.svelte'
  import EntityName from '$lib/ui/EntityName.svelte'
  import Icon from '$lib/ui/Icon.svelte'
  import Table from '$lib/ui/Table.svelte'
  import { queryParam } from '$lib/url'
  import SimMarket from './SimMarket.svelte'
  import { signed } from './checks'

  const COLUMNS = [
    { label: 'Market' },
    { label: 'On the venue', align: 'right' as const, width: '15%' },
    { label: 'Believed', align: 'right' as const, width: '15%' },
    { label: 'Agreement', width: '21%' },
    { label: 'Resting orders', align: 'right' as const, width: '14%' },
    { label: 'Details', hidden: true, width: '112px' },
  ]
  const ACCOUNT_COLUMNS = [
    { label: 'Account' }, { label: 'Equity', align: 'right' as const }, { label: 'Free', align: 'right' as const },
    { label: 'Margin', align: 'right' as const }, { label: 'Tracked by', width: '34%' },
  ]

  /** An order as the venue has it and as a task believes it, joined by id. */
  type Row = {
    id: string | null
    side: Side
    price: string
    venue: OrderData | null
    belief: (BeliefOrder & { task: string }) | null
    /** On the venue, though a task that lists its orders does not list it */
    stray: boolean
  }

  const open = queryParam('market', '')
  let killing: { id: string, x: number, y: number } | null = null

  $: markets = $simState?.markets ?? []
  $: accounts = $simState?.accounts ?? []
  $: beliefs = $simState?.beliefs ?? []
  $: running = new Set($liveTasks.filter(t => t.status === 'running').map(t => t.key))

  /** The market's orders, the ones that need a look first. */
  function orderRows(m: MarketData, bs: BeliefData[]): Row[] {
    const believed = bs.flatMap(b => (b.orders ?? []).map(o => ({ ...o, task: b.task })))
    const listed = bs.some(b => b.orders !== null)
    const out: Row[] = m.orders.map(o => {
      const belief = believed.find(b => b.id === o.id) ?? null
      return { id: o.id, side: o.side, price: o.price, venue: o, belief, stray: listed && !belief }
    })
    for (const b of believed) {
      if (b.id === null || !m.orders.some(o => o.id === b.id)) out.push({ id: b.id, side: b.side, price: b.price, venue: null, belief: b, stray: false })
    }
    return [...out.filter(r => r.stray), ...out.filter(r => !r.stray && !r.venue), ...out.filter(r => !r.stray && r.venue)]
  }

  function lastFills(market: string, events: EventData[]): FillData[] {
    const out: FillData[] = []
    for (let i = events.length - 1; i >= 0 && out.length < 10; i--) {
      const e = events[i]
      if (e.type === 'fill' && e.market === market) out.push(e)
    }
    return out
  }

  function differs(b: BeliefData): boolean {
    return b.position_agrees === false || b.orders_agree === false
  }

  /** How one task's belief stands against the venue. */
  function standing(b: BeliefData): { tone: Tone, word: string } {
    if (b.ready === false) return { tone: 'quiet', word: 'not ready yet' }
    if (differs(b)) return { tone: 'bad', word: `differs${b.disagreeing_for !== null ? ` for ${b.disagreeing_for.toFixed(1)} s` : ''}` }
    if (b.position_agrees === null && b.orders_agree === null) return { tone: 'quiet', word: 'not compared' }
    return { tone: 'good', word: 'agrees' }
  }

  /** A market's beliefs in one word: the worst of them. */
  function agreement(bs: BeliefData[]): { tone: Tone, word: string } {
    if (bs.length === 0) return { tone: 'quiet', word: '' }
    const all = bs.map(standing)
    return all.find(s => s.tone === 'bad') ?? all.find(s => s.tone === 'quiet') ?? all[0]
  }

  /** A State value, short: `{buy, sell}` as `buy x · sell y`, other objects as JSON. */
  function raw(v: unknown): string {
    if (v === undefined) return '–'
    if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
      const entries = Object.entries(v)
      if (entries.every(([, x]) => x === null || typeof x !== 'object')) return entries.map(([k, x]) => `${k} ${x}`).join(' · ') || '{}'
    }
    return typeof v === 'string' ? v : JSON.stringify(v)
  }

  function state(states: typeof $taskStates, task: string, name: string): unknown {
    return states[task]?.values[name]?.value
  }

  /** The task whose id is the account and that has a `free` or `held` State, if any runs. */
  function accountTask(states: typeof $taskStates, account: string): string | null {
    const has = (k: string) => 'free' in states[k].values || 'held' in states[k].values
    return Object.keys(states).find(k => k.slice(k.indexOf('/') + 1) === account && has(k)) ?? null
  }

  function openKill(e: MouseEvent, task: string) {
    e.stopPropagation()
    const r = (e.currentTarget as HTMLElement).getBoundingClientRect()
    // A press of the keyboard has no pointer: the menu then opens under the button.
    killing = { id: task, x: e.clientX || r.left, y: e.clientY || r.bottom }
  }
</script>

{#if markets.length === 0}
  <Empty title="This simulator has no market" icon="eye">Markets come from the <span class="mono">[sim.accounts]</span> tables of its config.</Empty>
{:else}
  <Table columns={COLUMNS} label="Positions on the venue and as believed" fixed>
    {#each markets as m (m.id)}
      {@const bs = beliefs.filter(b => b.market === m.id)}
      {@const ag = agreement(bs)}
      {@const rs = orderRows(m, bs)}
      {@const strays = rs.filter(r => r.stray).length}
      {@const on = $open === m.id}
      <tr class="row">
        <td class="c-what"><div class="ident"><SimMarket id={m.id} /></div></td>
        <td class="c-side r"><span class="only-phone faint">venue </span><span class="number">{signed(m.position)}</span></td>
        <td class="c-hide r">
          {#if bs.length === 1}<span class="number" class:off={bs[0].position_agrees === false}>{signed(bs[0].position)}</span>
          {:else if bs.length > 1}{bs.length} tasks
          {:else}<span class="faint">–</span>{/if}
        </td>
        <td class="c-full">{#if bs.length}<span class="stand {ag.tone}">{ag.word}</span>{/if}</td>
        <td class="c-hide r">
          {#if strays}<span class="stand bad">{strays} stray</span>{/if}
          <span class="number">{m.orders.length}</span>
        </td>
        <td class="act">
          <button class="btn small" aria-expanded={on} on:click={() => { $open = on ? '' : m.id }}>Details<Icon name={on ? 'caret-up' : 'caret-down'} size={12} /></button>
        </td>
      </tr>
      {#if on}
        {@const fs = lastFills(m.id, $simEvents)}
        <tr class="opened">
          <td colspan="6">
            <div class="detail">
              <section>
                <h3>Believed by</h3>
                {#if bs.length}
                  <ul class="believers">
                    {#each bs as b (b.task)}
                      {@const st = standing(b)}
                      <li>
                        <div class="b-head">
                          <EntityName kind="task" name={b.task} />
                          <span class="stand {st.tone}">{st.word}</span>
                          {#if running.has(b.task)}<button class="btn small danger kill" on:click={e => openKill(e, b.task)}>Kill</button>{/if}
                        </div>
                        <dl class="facts">
                          <div><dt>Position</dt><dd class="number" class:off={b.position_agrees === false}>{signed(b.position)}</dd></div>
                          <div><dt>Venue</dt><dd class="number">{signed(m.position)}</dd></div>
                          {#if b.orders_agree === false}<div><dt>Orders</dt><dd class="off">{b.missing.length} on the venue it does not list, {b.unknown.length} it lists that the venue does not have</dd></div>{/if}
                          <div><dt>In flight</dt><dd class="mono">{raw(state($taskStates, b.task, 'inflight'))}</dd></div>
                          <div><dt>Room</dt><dd class="mono">{raw(state($taskStates, b.task, 'room'))}</dd></div>
                        </dl>
                      </li>
                    {/each}
                  </ul>
                {:else}
                  <p class="none">No task has this market as its id with a <span class="mono">position</span> or <span class="mono">orders</span> state.</p>
                {/if}
                <p class="entry">Venue position <span class="number">{signed(m.position)}</span>{#if Number(m.entry)}, entered at <span class="number">{readPrice(m.entry, m.tick_size)}</span>{/if}</p>
              </section>

              <section>
                <h3>Resting orders <span class="n">{rs.length}</span></h3>
                {#if rs.length}
                  <ul class="lines only-phone">
                    {#each rs as r, i (r.id ?? `pending-${i}`)}
                      <li>
                        <span class="l1">
                          <span><span class:buy={r.side === 1} class:sell={r.side === -1}>{sideWord(r.side)}</span><span class="number">{r.venue ? `${dec(r.venue.remaining)} of ${dec(r.venue.qty)}` : ''} @ {readPrice(r.price, m.tick_size)}</span></span>
                          {#if r.stray}<span class="stand bad">stray</span>{:else if !r.venue}<span class="stand warn">not on the venue</span>{:else}<span class="muted">{r.belief?.status ?? ''}</span>{/if}
                        </span>
                        <span class="l2 mono">order {r.id ?? 'not known yet'}{r.belief?.owner ? ` · ${r.belief.owner}` : ''}</span>
                      </li>
                    {/each}
                  </ul>
                  <div class="scroll only-desktop">
                    <table class="mini" aria-label="Orders of {m.id}">
                      <thead><tr><th scope="col">Order</th><th scope="col">Side</th><th scope="col" class="r">Price</th><th scope="col" class="r">Left of</th><th scope="col">Owner</th><th scope="col">As believed</th></tr></thead>
                      <tbody>
                        {#each rs as r, i (r.id ?? `pending-${i}`)}
                          <tr>
                            <td class="mono">{r.id ?? '–'}</td>
                            <td class:buy={r.side === 1} class:sell={r.side === -1}>{sideWord(r.side)}</td>
                            <td class="r number">{readPrice(r.price, m.tick_size)}</td>
                            <td class="r number">{r.venue ? `${dec(r.venue.remaining)} / ${dec(r.venue.qty)}` : '–'}</td>
                            <td class="mono">{r.belief?.owner ?? '–'}</td>
                            <td>
                              {#if r.stray}<span class="stand bad">stray: no task lists it</span>
                              {:else if !r.venue}<span class="stand warn">not on the venue</span>
                              {:else}{r.belief?.status ?? '–'}{/if}
                            </td>
                          </tr>
                        {/each}
                      </tbody>
                    </table>
                  </div>
                {:else}
                  <p class="none">No order rests here, and none is believed to.</p>
                {/if}
              </section>

              <section>
                <h3>Last fills <span class="n">{fs.length}</span></h3>
                {#if fs.length}
                  <ul class="lines only-phone">
                    {#each fs as f (f.seq)}
                      <li>
                        <span class="l1">
                          <span><span class:buy={f.side === 1} class:sell={f.side === -1}>{sideWord(f.side)}</span><span class="number">{dec(f.qty)} @ {readPrice(f.price, m.tick_size)}</span><span class="muted">{f.maker ? 'maker' : 'taker'}</span></span>
                          <span class="mono t">{fmtAt(f.at)}</span>
                        </span>
                        <span class="l2">position after <span class="number">{signed(f.position)}</span></span>
                      </li>
                    {/each}
                  </ul>
                  <div class="scroll only-desktop">
                    <table class="mini" aria-label="Last fills of {m.id}">
                      <thead><tr><th scope="col">Sim time</th><th scope="col">Side</th><th scope="col" class="r">Size</th><th scope="col" class="r">Price</th><th scope="col">As</th><th scope="col" class="r">Position after</th></tr></thead>
                      <tbody>
                        {#each fs as f (f.seq)}
                          <tr>
                            <td class="mono t">{fmtAt(f.at)}</td>
                            <td class:buy={f.side === 1} class:sell={f.side === -1}>{sideWord(f.side)}</td>
                            <td class="r number">{dec(f.qty)}</td>
                            <td class="r number">{readPrice(f.price, m.tick_size)}</td>
                            <td>{f.maker ? 'maker' : 'taker'}</td>
                            <td class="r number">{signed(f.position)}</td>
                          </tr>
                        {/each}
                      </tbody>
                    </table>
                  </div>
                {:else}
                  <p class="none">No fill on this market among the events loaded.</p>
                {/if}
                <a class="linkbtn" href={withQuery(PAGES.sim, { tab: 'events', market: m.id })}>All events of this market<Icon name="arrow-right" size={12} /></a>
              </section>
            </div>
          </td>
        </tr>
      {/if}
    {/each}
  </Table>
{/if}

{#if accounts.length}
  <section class="accounts">
    <h2>Accounts</h2>
    <Table columns={ACCOUNT_COLUMNS} label="Accounts on the venue">
      {#each accounts as a (a.id)}
        {@const t = accountTask($taskStates, a.id)}
        <tr class="row">
          <td class="c-what"><div class="ident"><span class="aname">{a.id}</span></div></td>
          <td class="c-side r"><span class="only-phone faint">equity </span><span class="number">{readPrice(a.equity, '0.01')}<span class="number-unit">{a.quote}</span></span></td>
          <td class="c-hide r"><span class="number">{readPrice(a.free, '0.01')}</span></td>
          <td class="c-hide r"><span class="number">{readPrice(a.margin, '0.01')}</span></td>
          <td class="c-full" class:only-desktop={!t}>
            {#if t}
              <span class="by"><EntityName kind="task" name={t} /><span class="mono tracked">free {raw(state($taskStates, t, 'free'))}</span><span class="mono tracked">held {raw(state($taskStates, t, 'held'))}</span></span>
            {:else}
              <span class="faint">–</span>
            {/if}
          </td>
          <td class="c-full figures only-phone">free <span class="number">{readPrice(a.free, '0.01')}</span><span class="sep">·</span>margin <span class="number">{readPrice(a.margin, '0.01')}</span></td>
        </tr>
      {/each}
    </Table>
  </section>
{/if}

{#if killing}
  <KillMenu task={killing.id} x={killing.x} y={killing.y} on:close={() => { killing = null }} />
{/if}

<style>
  .stand { font-size: 12.5px; color: var(--muted); }
  .stand.good { color: var(--green-text); }
  .stand.warn { color: var(--yellow-text); }
  .stand.bad { color: var(--red-text); font-weight: 600; }
  h2 { margin-bottom: 8px; font-size: 12.5px; font-weight: 500; color: var(--muted); }
  .aname { font-family: var(--font-data); font-size: 13px; font-weight: 600; }
  .off { color: var(--red-text); font-weight: 600; }
  .act .btn :global(.icon) { color: var(--muted-2); }
  /* Who believes what on the left, over the page's height; the orders and the fills beside it, one under the other. */
  .detail { display: grid; grid-template-columns: minmax(220px, 1fr) minmax(0, 2fr); gap: 20px 32px; padding: 8px 0 12px 8px; }
  .detail > section:first-child { grid-row: span 2; }
  h3 { font-family: var(--font-data); font-size: 10.5px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted-2); margin-bottom: 8px; }
  h3 .n { margin-left: 4px; font-variant-numeric: tabular-nums; }
  .none, .entry { font-size: 12.5px; line-height: 1.5; color: var(--muted); }
  .entry { margin-top: 10px; }
  .believers { list-style: none; display: grid; gap: 12px; }
  .b-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
  .kill { margin-left: auto; }
  .facts { display: grid; gap: 3px; margin-top: 6px; font-size: 12.5px; }
  .facts div { display: grid; grid-template-columns: 72px minmax(0, 1fr); gap: 8px; }
  .facts dt { color: var(--muted-2); }
  .facts dd { overflow-wrap: anywhere; }
  .scroll { overflow-x: auto; }
  .mini { width: 100%; border-collapse: collapse; font-size: 12.5px; }
  .mini th {
    padding: 0 8px 6px 0; text-align: left; font-family: var(--font-data); font-size: 10px; font-weight: 600; letter-spacing: 0.08em;
    text-transform: uppercase; color: var(--muted-2); white-space: nowrap;
  }
  .mini td { padding: 3px 8px 3px 0; border: 0; white-space: nowrap; }
  .mini .r { text-align: right; }
  .mini th:last-child, .mini td:last-child { padding-right: 0; }
  .t { color: var(--muted); }
  .buy { color: var(--green-text); }
  .sell { color: var(--red-text); }
  .linkbtn { margin-top: 8px; }
  .accounts { margin-top: 28px; }
  .by { display: inline-flex; flex-wrap: wrap; align-items: baseline; gap: 2px 14px; }
  .tracked { font-size: 12px; color: var(--muted); }
  .sep { margin: 0 6px; }
  .lines { list-style: none; border-top: 1px solid var(--border-soft); }
  .lines li { display: grid; gap: 2px; padding: 8px 0; border-bottom: 1px solid var(--border-soft); font-size: 13px; }
  .l1 { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
  .l1 > span:first-child { display: inline-flex; flex-wrap: wrap; align-items: baseline; gap: 0 6px; }
  .l2 { font-size: 12px; color: var(--muted); overflow-wrap: anywhere; }
  @media (max-width: 900px) {
    .detail { grid-template-columns: minmax(0, 1fr); }
    .detail > section:first-child { grid-row: auto; }
  }
  @media (max-width: 768px) {
    /* The agreement under the market, beside the Details button. */
    tr.row td.c-full { grid-column: 1; padding-left: 0; }
    tr.row td.act { grid-column: 2; grid-row: 2; padding-left: 0; justify-self: end; }
    tr.row td.figures { grid-column: 1 / -1; grid-row: 2; font-size: 12.5px; color: var(--muted); }
    .detail { padding: 4px 0 8px; }
  }
</style>
