<!-- One market's book, opened from its row: the top five levels a side as the venue has them, and the settings of the
     simulated crowd that makes them. A change shows in the ladder beside it. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import * as api from '$lib/api'
  import { bps, dec, patchSim, readPrice, simBookDefaults } from '$lib/sim'
  import type { BookConfigData, MarketData } from '$lib/sim'

  export let market: MarketData

  const dispatch = createEventDispatcher<{ applied: void }>()

  type Field = keyof BookConfigData

  /** The crowd settings; relative ones are edited in basis points. */
  const FIELDS: { key: Field, label: string, unit: string, hint: string }[] = [
    { key: 'half_spread', label: 'Half spread', unit: 'bps', hint: 'How far the crowd’s best bid and ask are from the mid.' },
    { key: 'level_step', label: 'Level step', unit: 'bps', hint: 'The distance from one crowd level to the next.' },
    { key: 'level_qty', label: 'Size per level', unit: '', hint: 'What the crowd shows at each level, in units of the asset, give or take half.' },
    { key: 'levels', label: 'Levels a side', unit: '', hint: 'How many levels the crowd keeps on each side.' },
    { key: 'touch_fill', label: 'Touch fill', unit: '', hint: 'The share of a resting order filled per tick while the crowd’s opposite best is at its price, from 0 to 1.' },
    { key: 'basis', label: 'Basis', unit: 'bps', hint: 'How far this market’s mid is from the asset’s price.' },
  ]

  /** Inputs being edited, as typed; they stay as typed while the book moves. */
  let drafts: Partial<Record<Field, string>> = {}
  let busy = ''
  let error = ''

  $: m = market
  $: changes = typedChanges(m, drafts)
  $: defaults = $simBookDefaults[m.id]
  $: resetTo = defaults ? diff(m, defaults) : {}
  $: ownBids = ours(m, 1)
  $: ownAsks = ours(m, -1)
  $: rows = Array.from({ length: 5 }, (_, i) => [m.bids[i], m.asks[i]] as const)

  /** A decimal string of a number, without float noise or trailing zeros. */
  function num(x: number): string {
    return dec(x.toFixed(10))
  }

  function shown(book: BookConfigData, f: (typeof FIELDS)[number]): string {
    return f.unit === 'bps' ? bps(book[f.key]) : dec(String(book[f.key]))
  }

  /** The fields whose typed value differs from the book's, as the engine takes them. */
  function typedChanges(of: MarketData, typed: Partial<Record<Field, string>>): Partial<BookConfigData> {
    const out: Record<string, string | number> = {}
    for (const f of FIELDS) {
      const v = typed[f.key]?.trim()
      if (!v || v === shown(of.book, f)) continue
      out[f.key] = f.key === 'levels' ? Number(v) : f.unit === 'bps' ? num(Number(v) / 1e4) : v
    }
    return out as Partial<BookConfigData>
  }

  /** The fields where `target` differs from the book. */
  function diff(of: MarketData, target: BookConfigData): Partial<BookConfigData> {
    const out: Record<string, string | number> = {}
    for (const f of FIELDS) if (Number(target[f.key]) !== Number(of.book[f.key])) out[f.key] = target[f.key]
    return out as Partial<BookConfigData>
  }

  async function patch(what: string, change: Partial<BookConfigData>) {
    if (!Object.keys(change).length || busy) return
    busy = what
    error = ''
    try {
      const got = await api.patchMarket(m.id, change)
      patchSim(s => ({ ...s, markets: s.markets.map(x => x.id === got.id ? got : x) }))
      drafts = {}
      dispatch('applied')
    } catch (e) {
      error = api.describeError(e)
    } finally {
      busy = ''
    }
  }

  /** Prices we rest at, per side. */
  function ours(of: MarketData, side: 1 | -1): number[] {
    return of.orders.filter(o => o.side === side).map(o => Number(o.price))
  }

  function type(key: Field, e: Event) {
    drafts = { ...drafts, [key]: (e.target as HTMLInputElement).value }
  }
</script>

<div class="book">
  <table class="ladder" aria-label="Top of the book of {m.id}">
    <thead><tr><th scope="col">Size</th><th scope="col">Bid</th><th scope="col">Ask</th><th scope="col">Size</th></tr></thead>
    <tbody>
      {#each rows as [bid, ask], i (i)}
        {@const ownBid = !!bid && ownBids.includes(Number(bid.price))}
        {@const ownAsk = !!ask && ownAsks.includes(Number(ask.price))}
        <tr>
          <td class="size">{bid ? dec(bid.qty) : ''}</td>
          <td class="bid" class:own={ownBid}>{#if ownBid}<span class="sr-only">our order rests here: </span>{/if}{bid ? readPrice(bid.price, m.tick_size) : ''}</td>
          <td class="ask" class:own={ownAsk}>{#if ownAsk}<span class="sr-only">our order rests here: </span>{/if}{ask ? readPrice(ask.price, m.tick_size) : ''}</td>
          <td class="size">{ask ? dec(ask.qty) : ''}</td>
        </tr>
      {/each}
    </tbody>
    <caption>{ownBids.length + ownAsks.length ? 'A marked price is a level one of our orders rests at.' : 'None of our orders rests on this book.'}</caption>
  </table>

  <form class="crowd" on:submit|preventDefault={() => patch('apply', changes)}>
    <h3>Crowd settings</h3>
    <div class="fields">
      {#each FIELDS as f (f.key)}
        <label class="fld" title={f.hint}>
          <span class="fl">{f.label}</span>
          <span class="fi-num" class:has-unit={f.unit}>
            <input
              class="fi mono" class:edited={changes[f.key] !== undefined} inputmode="decimal" autocomplete="off"
              value={drafts[f.key] ?? shown(m.book, f)} on:input={e => type(f.key, e)}
            />
            {#if f.unit}<span class="fi-unit">{f.unit}</span>{/if}
          </span>
        </label>
      {/each}
    </div>
    <div class="acts">
      <button class="btn primary" disabled={!Object.keys(changes).length} aria-busy={busy === 'apply'}>Apply</button>
      <button type="button" class="btn" aria-busy={busy === 'widen'} title="Half spread × 4" on:click={() => patch('widen', { half_spread: num(Number(m.book.half_spread) * 4) })}>Widen ×4</button>
      <button type="button" class="btn" aria-busy={busy === 'thin'} title="Size per level × 0.2" on:click={() => patch('thin', { level_qty: num(Number(m.book.level_qty) * 0.2) })}>Thin ×0.2</button>
      <button type="button" class="btn ghost" disabled={!Object.keys(resetTo).length} aria-busy={busy === 'reset'} title="Back to the settings this market started with" on:click={() => patch('reset', resetTo)}>Reset</button>
    </div>
    {#if error}<p class="failed" role="alert">{error}</p>{/if}
    <details>
      <summary>What each setting does</summary>
      <dl>{#each FIELDS as f (f.key)}<dt>{f.label}</dt><dd>{f.hint}</dd>{/each}</dl>
    </details>
  </form>
</div>

<style>
  .book { display: flex; flex-wrap: wrap; gap: 20px 40px; align-items: flex-start; padding: 8px 0 12px 40px; }
  .ladder { border-collapse: collapse; font-family: var(--font-data); font-size: 12.5px; }
  .ladder th {
    padding: 0 10px 6px; text-align: right; font-size: 10px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted-2);
  }
  .ladder td { padding: 3px 10px; text-align: right; min-width: 76px; border: 0; }
  .ladder .size { color: var(--muted); }
  .ladder .bid { color: var(--green-text); background: var(--green-soft); }
  .ladder .ask { color: var(--red-text); background: var(--red-soft); }
  .ladder .own { font-weight: 700; box-shadow: inset 2px 0 0 currentColor; }
  caption { caption-side: bottom; padding-top: 8px; text-align: left; font-family: var(--font-body); font-size: 12px; color: var(--muted-2); }

  .crowd { flex: 1 1 360px; max-width: 520px; min-width: 0; }
  h3 { font-family: var(--font-data); font-size: 10.5px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted-2); margin-bottom: 10px; }
  .fields { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px 12px; }
  .fld { display: block; min-width: 0; }
  .fld .fl { margin-bottom: 4px; }
  .fi.edited { border-color: var(--yellow); }
  .acts { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
  .failed { margin-top: 10px; padding: 8px 10px; border-radius: var(--radius); background: var(--red-soft); color: var(--red-text); font-size: 12.5px; overflow-wrap: anywhere; }
  details { margin-top: 12px; font-size: 12.5px; color: var(--muted); }
  summary { cursor: pointer; width: fit-content; min-height: 24px; color: var(--muted); }
  summary:hover { color: var(--text); }
  dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 14px; margin-top: 6px; }
  dt { color: var(--text-soft); font-weight: 500; }
  @media (max-width: 768px) {
    .book { padding: 4px 0 8px; gap: 16px; }
    /* The table around this panel turns its cells into blocks on a phone; the ladder stays a table. */
    table.ladder { width: 100%; }
    table.ladder tbody { display: table-row-group; }
    table.ladder tr { display: table-row; }
    table.ladder td { display: table-cell; min-width: 0; padding: 5px 8px; }
    .fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    summary { padding: 10px 0; min-height: 40px; }
    dl { grid-template-columns: 1fr; gap: 0; }
    dd { margin-bottom: 8px; }
  }
</style>
