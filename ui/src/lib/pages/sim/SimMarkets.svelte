<!-- Sim, Markets: each asset with its price and the buttons that move it, then its markets, one row each. "Book" opens a
     market's ladder and crowd settings (its basis among them) in place (`?market=`), one at a time. -->
<script lang="ts">
  import * as api from '$lib/api'
  import { bps, dec, patchSim, readPrice, simState } from '$lib/sim'
  import type { AssetData, MarketData } from '$lib/sim'
  import Empty from '$lib/ui/Empty.svelte'
  import Icon from '$lib/ui/Icon.svelte'
  import Table from '$lib/ui/Table.svelte'
  import { flash } from '$lib/ui/motion'
  import { queryParam } from '$lib/url'
  import AssetDialog from './AssetDialog.svelte'
  import AssetIcon from './AssetIcon.svelte'
  import SimBook from './SimBook.svelte'
  import SimMarket from './SimMarket.svelte'
  import { signed } from './checks'

  const COLUMNS = [
    { label: 'Market' },
    { label: 'Mid', align: 'right' as const, width: '18%' },
    { label: 'Spread', align: 'right' as const, width: '16%' },
    { label: 'Position', align: 'right' as const, width: '16%' },
    { label: 'Book', hidden: true, width: '104px' },
  ]
  const NUDGES = [['−1%', '-0.01'], ['−0.1%', '-0.001'], ['+0.1%', '0.001'], ['+1%', '0.01']] as const

  const open = queryParam('market', '')

  /** How often the user moved each asset's price and changed each book: what the figures are highlighted on, not the price's own walk. */
  let moved: Record<string, number> = {}
  let booked: Record<string, number> = {}
  /** The move running on an asset */
  let busy: Record<string, string> = {}
  let errors: Record<string, string> = {}
  /** The asset whose price is being set, by id: the dialog follows its price as it walks */
  let settingId: string | null = null
  $: setting = assets.find(a => a.id === settingId) ?? null

  $: assets = $simState?.assets ?? []
  $: markets = $simState?.markets ?? []

  /** The finest tick among an asset's markets. */
  function tickOf(a: AssetData, all: MarketData[]): string {
    const ticks = all.filter(m => m.asset === a.id).map(m => m.tick_size)
    return ticks.sort((x, y) => Number(x) - Number(y))[0] ?? '0.01'
  }

  /** An asset's price at its finest tick, and with four figures at least: 0.1234, not 0.1. */
  function readMid(a: AssetData, all: MarketData[]): string {
    const n = Number(a.mid)
    const places = dec(tickOf(a, all)).split('.')[1]?.length ?? 0
    const figures = n > 0 ? Math.max(0, 3 - Math.floor(Math.log10(n))) : 0
    const most = Math.min(12, Math.max(places, figures))
    return n.toLocaleString('en', { minimumFractionDigits: Math.min(places, most), maximumFractionDigits: most })
  }

  async function nudge(a: AssetData, move: string) {
    if (busy[a.id]) return
    busy = { ...busy, [a.id]: move }
    errors = { ...errors, [a.id]: '' }
    try {
      const got = await api.moveMid(a.id, move)
      patchSim(s => ({ ...s, assets: s.assets.map(x => x.id === got.id ? got : x) }))
      moved = { ...moved, [a.id]: (moved[a.id] ?? 0) + 1 }
    } catch (e) {
      errors = { ...errors, [a.id]: api.describeError(e) }
    } finally {
      busy = { ...busy, [a.id]: '' }
    }
  }

  function spread(m: MarketData): { bps: string, ticks: number } | null {
    const [bid, ask] = [m.bids[0], m.asks[0]]
    if (!bid || !ask) return null
    const s = Number(ask.price) - Number(bid.price)
    return { bps: bps(s / Number(m.mid)), ticks: Math.round(s / Number(m.tick_size)) }
  }
</script>

{#if assets.length === 0}
  <Empty title="This simulator has no market" icon="chart-bar">Markets come from the <span class="mono">[sim.accounts]</span> tables of its config.</Empty>
{:else}
  <Table columns={COLUMNS} label="Simulated markets" fixed>
    {#each assets as a (a.id)}
      <tr class="group">
        <td colspan="5">
          <div class="g">
            <AssetIcon asset={a} />
            <span class="gname">{a.id}</span>
            <span class="number price" title="{dec(a.mid)}, volatility {dec(a.volatility)}" use:flash={moved[a.id] ?? 0}>{readMid(a, markets)}</span>
            {#if a.script_left}<span class="script">{a.script_left} scripted {a.script_left === 1 ? 'jump' : 'jumps'} left</span>{/if}
            <span class="gnote moves">
              {#each NUDGES as [label, move] (move)}
                <button class="btn small" aria-busy={busy[a.id] === move} aria-label="Move the price of {a.id} by {label}" on:click={() => nudge(a, move)}>{label}</button>
              {/each}
              <button class="btn small ghost" aria-label="Set the price or volatility of {a.id}" on:click={() => { settingId = a.id }}>Edit</button>
            </span>
          </div>
          {#if errors[a.id]}<p class="failed" role="alert">Could not move {a.id}: {errors[a.id]}</p>{/if}
        </td>
      </tr>
      {#each markets.filter(m => m.asset === a.id) as m (m.id)}
        {@const s = spread(m)}
        {@const on = $open === m.id}
        <tr class="row">
          <td class="c-what">
            <div class="ident"><div>
              <SimMarket id={m.id} />
              <div class="sub only-phone"><span class="number">{readPrice(m.mid, m.tick_size)}</span>{#if s}<span class="sep">·</span>spread <span class="number">{s.bps}<span class="number-unit">bps</span></span>{/if}</div>
            </div></div>
          </td>
          <td class="c-hide r"><span class="number">{readPrice(m.mid, m.tick_size)}</span></td>
          <td class="c-hide r">
            {#if s}<span class="number" title="{s.ticks} ticks" use:flash={booked[m.id] ?? 0}>{s.bps}<span class="number-unit">bps</span></span>{:else}<span class="faint">–</span>{/if}
          </td>
          <td class="c-side r">
            <span class="only-phone faint">position </span><span class="number" class:long={Number(m.position) > 0} class:short={Number(m.position) < 0}>{signed(m.position)}</span>
          </td>
          <td class="act">
            <button class="btn small" aria-expanded={on} on:click={() => { $open = on ? '' : m.id }}>Book<Icon name={on ? 'caret-up' : 'caret-down'} size={12} /></button>
          </td>
        </tr>
        {#if on}
          <tr class="opened"><td colspan="5"><SimBook market={m} on:applied={() => { booked = { ...booked, [m.id]: (booked[m.id] ?? 0) + 1 } }} /></td></tr>
        {/if}
      {/each}
    {/each}
  </Table>
{/if}

{#if setting}
  {@const a = setting}
  <AssetDialog asset={a} price={readMid(a, markets)} on:close={() => { settingId = null }} on:done={() => { settingId = null; moved = { ...moved, [a.id]: (moved[a.id] ?? 0) + 1 } }} />
{/if}

<style>
  .price { font-size: 13px; color: var(--text); margin-left: 4px; }
  .script { font-size: 12px; color: var(--muted); }
  .moves { display: inline-flex; flex-wrap: wrap; gap: 4px; }
  .moves .btn { font-family: var(--font-data); min-width: 52px; }
  .long { color: var(--green-text); }
  .short { color: var(--red-text); }
  .failed { margin-top: 6px; font-size: 12.5px; color: var(--red-text); overflow-wrap: anywhere; }
  .act .btn :global(.icon) { color: var(--muted-2); }
  .sep { margin: 0 6px; }
  @media (max-width: 768px) {
    /* The market with its figures on the left, its position over the Book button on the right. */
    tr.row td.c-what { grid-row: 1 / span 2; }
    tr.row td.act { grid-column: 2; grid-row: 2; padding-left: 0; justify-self: end; }
    .moves { padding-left: 0 !important; }
    .moves .btn { flex: 1 1 0; min-width: 0; padding: 0 4px; }
  }
</style>
