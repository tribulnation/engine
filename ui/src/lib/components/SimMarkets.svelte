<!-- Sim page, Markets tab: price shocks per asset, and each market's book with its crowd settings. -->
<script lang="ts">
  import * as api from '$lib/api'
  import { bps, dec, fmtPrice, simBookDefaults, simState } from '$lib/sim'
  import type { BookConfigData, MarketData } from '$lib/sim'

  type Field = keyof BookConfigData

  /** The book inputs: relative fields are edited in basis points. */
  const FIELDS: { key: Field, label: string, bps: boolean, hint: string }[] = [
    { key: 'half_spread', label: 'half spread', bps: true, hint: 'Distance of the crowd’s best bid and ask from the mid, bps' },
    { key: 'level_step', label: 'level step', bps: true, hint: 'Distance between crowd levels, bps' },
    { key: 'level_qty', label: 'level qty', bps: false, hint: 'Crowd size per level, asset units, ±50 %' },
    { key: 'levels', label: 'levels', bps: false, hint: 'Crowd levels per side' },
    { key: 'touch_fill', label: 'touch fill', bps: false, hint: 'Share of a resting order filled per tick while the crowd’s opposite best equals its price (0–1)' },
    { key: 'basis', label: 'basis', bps: true, hint: 'Offset of this market’s mid from the asset’s, bps' },
  ]
  const SHOCKS = [['−1%', '-0.01'], ['−0.1%', '-0.001'], ['+0.1%', '0.001'], ['+1%', '0.01']] as const

  /** Inputs being edited, by market then field, as typed. */
  let drafts: Record<string, Partial<Record<Field, string>>> = {}
  let assetDrafts: Record<string, { mid?: string, volatility?: string }> = {}
  /** Errors by asset or market id. */
  let errors: Record<string, string> = {}
  let busy: Record<string, boolean> = {}

  $: assets = $simState?.assets ?? []
  $: markets = $simState?.markets ?? []

  /** A decimal string of a number, without float noise or trailing zeros. */
  function num(x: number): string {
    return dec(x.toFixed(10))
  }

  function shown(m: MarketData, f: (typeof FIELDS)[number]): string {
    const v = m.book[f.key]
    return f.bps ? bps(v) : dec(String(v))
  }

  function wire(f: Field, typed: string): string | number {
    if (f === 'levels') return Number(typed)
    return FIELDS.find(x => x.key === f)?.bps ? num(Number(typed) / 1e4) : typed.trim()
  }

  /** The fields whose typed value (in `d`, the market's drafts) differs from the book's. */
  function changes(m: MarketData, d: Partial<Record<Field, string>> = {}): Partial<BookConfigData> {
    const out: Record<string, string | number> = {}
    for (const f of FIELDS) {
      const typed = d[f.key]
      if (typed !== undefined && typed.trim() !== '' && typed.trim() !== shown(m, f)) out[f.key] = wire(f.key, typed)
    }
    return out as Partial<BookConfigData>
  }

  /** The fields where `target` differs from the book. */
  function diff(m: MarketData, target: BookConfigData): Partial<BookConfigData> {
    const out: Record<string, string | number> = {}
    for (const f of FIELDS) if (Number(target[f.key]) !== Number(m.book[f.key])) out[f.key] = target[f.key]
    return out as Partial<BookConfigData>
  }

  async function run(id: string, f: () => Promise<unknown>, after?: () => void) {
    busy = { ...busy, [id]: true }
    errors = { ...errors, [id]: '' }
    try {
      await f()
      after?.()
    } catch (e) {
      errors = { ...errors, [id]: api.describeError(e) }
    } finally {
      busy = { ...busy, [id]: false }
    }
  }

  function patch(m: MarketData, c: Partial<BookConfigData>, clear = false) {
    if (!Object.keys(c).length) return
    run(m.id, () => api.patchMarket(m.id, c), () => { if (clear) drafts = { ...drafts, [m.id]: {} } })
  }

  function setAsset(id: string, key: 'mid' | 'volatility') {
    const v = assetDrafts[id]?.[key]?.trim()
    if (!v) return
    const call = key === 'mid' ? () => api.setMid(id, v) : () => api.setVolatility(id, v)
    run(id, call, () => { assetDrafts = { ...assetDrafts, [id]: { ...assetDrafts[id], [key]: undefined } } })
  }

  function spread(m: MarketData): string {
    const [bid, ask] = [m.bids[0], m.asks[0]]
    if (!bid || !ask) return '—'
    const s = Number(ask.price) - Number(bid.price)
    return `${bps(s / Number(m.mid))} bps · ${Math.round(s / Number(m.tick_size))} ticks`
  }

  /** Prices we rest at, per side. */
  function ours(m: MarketData, side: 1 | -1): Set<string> {
    return new Set(m.orders.filter(o => o.side === side).map(o => o.price))
  }

  function same(a: string, set: Set<string>): boolean {
    for (const p of set) if (Number(p) === Number(a)) return true
    return false
  }

  /** Rows of the 5 × 2 ladder. */
  function ladder(m: MarketData) {
    return Array.from({ length: Math.max(m.bids.length, m.asks.length, 5) }, (_, i) => [m.bids[i], m.asks[i]] as const).slice(0, 5)
  }

  function typeAsset(id: string, key: 'mid' | 'volatility', e: Event) {
    assetDrafts = { ...assetDrafts, [id]: { ...assetDrafts[id], [key]: (e.target as HTMLInputElement).value } }
  }

  function input(id: string, field: Field, e: Event) {
    drafts = { ...drafts, [id]: { ...drafts[id], [field]: (e.target as HTMLInputElement).value } }
  }
</script>

{#each assets as a (a.id)}
  <section class="card">
    <header class="asset">
      <div class="asset-id">
        <span class="sym">{a.id}</span>
        <span class="mid mono">{dec(a.mid)}</span>
        {#if a.script_left}<span class="chip c-purple" title="Scripted jumps not applied yet">{a.script_left} scripted</span>{/if}
      </div>
      <div class="shocks">
        {#each SHOCKS as [label, move] (move)}
          <button class="btn small" class:up={!move.startsWith('-')} class:down={move.startsWith('-')} disabled={busy[a.id]} on:click={() => run(a.id, () => api.moveMid(a.id, move))}>{label}</button>
        {/each}
      </div>
      <form class="inline" on:submit|preventDefault={() => setAsset(a.id, 'mid')}>
        <label class="label" for="mid-{a.id}">mid</label>
        <input id="mid-{a.id}" class="fi mono small" inputmode="decimal" placeholder={dec(a.mid)} value={assetDrafts[a.id]?.mid ?? ''} on:input={e => typeAsset(a.id, 'mid', e)} />
        <button class="btn small" disabled={busy[a.id] || !assetDrafts[a.id]?.mid}>Set mid</button>
      </form>
      <form class="inline" on:submit|preventDefault={() => setAsset(a.id, 'volatility')}>
        <label class="label" for="vol-{a.id}" title="Relative standard deviation per √second of the random walk">volatility</label>
        <input id="vol-{a.id}" class="fi mono small" inputmode="decimal" placeholder={dec(a.volatility)} value={assetDrafts[a.id]?.volatility ?? ''} on:input={e => typeAsset(a.id, 'volatility', e)} />
        <button class="btn small" disabled={busy[a.id] || !assetDrafts[a.id]?.volatility}>Set</button>
      </form>
    </header>
    {#if errors[a.id]}<div class="ferr pad">{errors[a.id]}</div>{/if}

    {#each markets.filter(m => m.asset === a.id) as m (m.id)}
      {@const c = changes(m, drafts[m.id])}
      {@const dflt = $simBookDefaults[m.id]}
      {@const resetTo = dflt ? diff(m, dflt) : {}}
      {@const ownBids = ours(m, 1)}
      {@const ownAsks = ours(m, -1)}
      <div class="market">
        <div class="m-head">
          <span class="mono m-id">{m.id}</span>
          <span class="kv"><span class="label">mid</span> <span class="mono">{fmtPrice(m.mid, m.tick_size)}</span></span>
          <span class="kv"><span class="label">basis</span> <span class="mono">{bps(m.book.basis)} bps</span></span>
          <span class="kv"><span class="label">spread</span> <span class="mono">{spread(m)}</span></span>
          <span class="kv"><span class="label">position</span> <span class="mono" class:pos={Number(m.position) > 0} class:neg={Number(m.position) < 0}>{dec(m.position)}</span></span>
        </div>
        <div class="m-body">
          <table class="ladder mono" aria-label="Depth of {m.id}">
            <thead><tr><th>bid qty</th><th>bid</th><th>ask</th><th>ask qty</th></tr></thead>
            <tbody>
              {#each ladder(m) as [bid, ask], i (i)}
                <tr>
                  <td class="q">{bid ? dec(bid.qty) : ''}</td>
                  <td class="bid" class:own={bid && same(bid.price, ownBids)} title={bid && same(bid.price, ownBids) ? 'Our resting order is at this level' : undefined}>{bid ? fmtPrice(bid.price, m.tick_size) : ''}</td>
                  <td class="ask" class:own={ask && same(ask.price, ownAsks)} title={ask && same(ask.price, ownAsks) ? 'Our resting order is at this level' : undefined}>{ask ? fmtPrice(ask.price, m.tick_size) : ''}</td>
                  <td class="q">{ask ? dec(ask.qty) : ''}</td>
                </tr>
              {/each}
            </tbody>
          </table>

          <form class="book" on:submit|preventDefault={() => patch(m, c, true)}>
            {#each FIELDS as f (f.key)}
              <label class="field" title={f.hint}>
                <span class="label">{f.label}{f.bps ? ' (bps)' : ''}</span>
                <input
                  class="fi mono small"
                  class:edited={c[f.key] !== undefined}
                  inputmode="decimal"
                  value={drafts[m.id]?.[f.key] ?? shown(m, f)}
                  on:input={e => input(m.id, f.key, e)}
                />
              </label>
            {/each}
            <div class="book-actions">
              <button class="btn small primary" disabled={busy[m.id] || !Object.keys(c).length}>Apply</button>
              <button type="button" class="btn small" disabled={busy[m.id]} on:click={() => patch(m, { half_spread: num(Number(m.book.half_spread) * 4) })} title="Half spread × 4">Widen ×4</button>
              <button type="button" class="btn small" disabled={busy[m.id]} on:click={() => patch(m, { level_qty: num(Number(m.book.level_qty) * 0.2) })} title="Level qty × 0.2">Thin ×0.2</button>
              <button type="button" class="btn small ghost" disabled={busy[m.id] || !Object.keys(resetTo).length} on:click={() => patch(m, resetTo, true)} title="Back to the settings first seen">Reset</button>
            </div>
          </form>
        </div>
        {#if errors[m.id]}<div class="ferr">{errors[m.id]}</div>{/if}
      </div>
    {/each}
  </section>
{:else}
  <div class="empty"><div class="empty-title">No assets</div></div>
{/each}

<style>
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: var(--r); margin-bottom: var(--s4); }
  .asset {
    display: flex; flex-wrap: wrap; align-items: center; gap: var(--s3);
    padding: var(--s3) var(--s4); border-bottom: 1px solid var(--border);
  }
  .asset-id { display: flex; align-items: baseline; gap: var(--s2); }
  .sym { font-size: var(--fs-lg); font-weight: 600; }
  .mid { font-size: var(--fs-lg); }
  .shocks { display: flex; gap: 2px; }
  .btn.up { color: var(--green); }
  .btn.down { color: var(--red); }
  .inline { display: flex; align-items: center; gap: var(--s1); }
  .fi.small { height: 24px; padding: 0 var(--s2); font-size: var(--fs-sm); width: 96px; }
  .fi.edited { border-color: var(--yellow); }
  .pad { padding: var(--s1) var(--s4); }

  .market { padding: var(--s3) var(--s4); border-bottom: 1px solid var(--border); }
  .market:last-child { border-bottom: none; }
  .m-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: var(--s1) var(--s4); margin-bottom: var(--s2); }
  .m-id { font-weight: 600; font-size: var(--fs-md); }
  .kv { font-size: var(--fs-sm); display: inline-flex; gap: 6px; align-items: baseline; }
  .pos { color: var(--green); }
  .neg { color: var(--red); }
  .m-body { display: flex; flex-wrap: wrap; gap: var(--s4); align-items: flex-start; }

  .ladder { border-collapse: collapse; font-size: var(--fs-sm); }
  .ladder th { font-family: inherit; font-size: var(--fs-label); font-weight: 600; color: var(--text-3); padding: 0 var(--s2) 2px; text-align: right; }
  .ladder td { padding: 1px var(--s2); text-align: right; }
  .ladder .q { color: var(--text-3); }
  .ladder .bid { color: var(--green); background: var(--green-dim); }
  .ladder .ask { color: var(--red); background: var(--red-dim); }
  .ladder .own { font-weight: 700; box-shadow: inset 0 0 0 1px currentColor; }
  .ladder .own::before { content: '● '; font-size: 8px; vertical-align: middle; }

  .book { display: grid; grid-template-columns: repeat(3, minmax(90px, 1fr)); gap: var(--s2) var(--s3); flex: 1; min-width: 280px; max-width: 460px; }
  .field { display: flex; flex-direction: column; gap: 2px; }
  .field .fi.small { width: 100%; }
  .book-actions { grid-column: 1 / -1; display: flex; flex-wrap: wrap; gap: var(--s1); }

  @media (max-width: 720px) {
    .asset, .market { padding-left: var(--s3); padding-right: var(--s3); }
    .book { grid-template-columns: repeat(2, minmax(0, 1fr)); min-width: 0; width: 100%; }
    .m-body { flex-direction: column; }
  }
</style>
