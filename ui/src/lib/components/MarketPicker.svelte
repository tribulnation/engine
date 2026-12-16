<!--
  Input for an `AccountId`, `ExchangeId` or `MarketId` param. The ID can be typed, or built by
  clicking through the catalogue: exchange (an account the gateway knows), then market type,
  then market. `stop` picks the step that completes the ID: `account` sets `<account>`,
  `exchange` sets `<account>:<exchange>`, and `market` (the default) the full market ID.
  Browsing starts at the step the current value points to, or the placeholder (e.g. the
  param's default) when the input is empty, but never past `stop`.

  The ID's venue shows as its catalogue icon before the input, and a market's name on a
  line under it (`dYdX · BTC/USD · perp`, the same place at every width), once the catalogue
  knows them; an ID it doesn't know is left as typed. An empty input asks to pick one; the
  shape of the ID is on its hover.

  In a form about one asset (`FORM_ASSET`, e.g. a hedge group's), the accounts that trade it,
  the market types that list it and its markets come first; any market can still be picked.

  Picking a market from the list also fires `pick` with its catalogue entry (e.g. for its
  multiplier). The `before` and `after` slots add inputs to the row, around the ID.
-->
<script lang="ts">
  import { createEventDispatcher, getContext, onDestroy } from 'svelte'
  import { readable } from 'svelte/store'
  import SearchList from './SearchList.svelte'
  import CatalogueIcon from './CatalogueIcon.svelte'
  import { describeError } from '$lib/api'
  import {
    accountTerms, exchangeLabel, exchangeTerms, formatExchangeId, formatMarketId, hasMultiplier,
    loadMarketAccounts, loadMarketListing, marketName, marketPair, marketTerms, parseExchangeId,
    parseMarketId,
  } from '$lib/markets'
  import type { MarketAccount, MarketEntry, MarketExchange, MarketListing } from '$lib/markets'
  import { assetAccountsFirst, assetExchangesFirst, assetMarketsFirst, FORM_ASSET, loadAsset } from '$lib/assets'
  import type { AssetEntry, FormAsset } from '$lib/assets'

  export let value = ''
  export let id: string | undefined = undefined
  /** An ID shown while empty (a default); without one the input asks to pick. */
  export let placeholder: string | undefined = undefined
  export let invalid = false
  /** Step whose pick completes the ID and closes the picker. */
  export let stop: 'account' | 'exchange' | 'market' = 'market'

  /** The shape of the ID `stop` builds. */
  const SHAPE = {
    account: 'account',
    exchange: 'account:exchange',
    market: 'account:exchange:market',
  }
  const ASK = {
    account: 'Pick an account',
    exchange: 'Pick an exchange',
    market: 'Pick a market',
  }

  type Step = {
    kind: 'account'
  } | {
    kind: 'exchange'
    account: MarketAccount
    listing: MarketListing
  } | {
    kind: 'market'
    account: MarketAccount
    listing: MarketListing
    exchange: MarketExchange
  }

  const dispatch = createEventDispatcher<{ change: string, pick: MarketEntry }>()

  /** The asset the form is about, whose markets come first; none outside such a form */
  const formAsset = getContext<FormAsset | undefined>(FORM_ASSET) ?? readable(null)
  /** Its catalogue entry, for the accounts that trade it; looked up when the picker opens */
  let assetEntry: AssetEntry | null = null
  $: asset = $formAsset
  $: if (open && asset && assetEntry?.id !== asset) {
    const wanted = asset
    loadAsset(wanted).then(a => { if (alive && asset === wanted) assetEntry = a }).catch(() => {})
  }
  $: tradedBy = asset && assetEntry?.id === asset ? assetEntry : null

  let open = false
  let step: Step = { kind: 'account' }
  let accounts: MarketAccount[] = []
  let loading = false
  let error: string | null = null

  /** Run a request with a loading state; failures are shown in the panel. */
  async function request(action: () => Promise<void>) {
    loading = true
    error = null
    try {
      await action()
    } catch (e) {
      error = describeError(e)
    } finally {
      loading = false
    }
  }

  function setValue(next: string) {
    value = next
    dispatch('change', next)
  }

  $: shownPlaceholder = placeholder ?? ASK[stop]

  // The ID's name, from the catalogue: looked up once there is an ID; a failure leaves the ID as typed.
  let known: MarketAccount[] = []
  let listed: Record<string, MarketListing | undefined> = {}
  let alive = true
  onDestroy(() => { alive = false })
  $: if (value && !known.length) lookUp()
  $: named = value ? marketName(value, known, listed) : null
  $: owner = known.find(a => a.id === value.split(':')[0])
  $: if (owner && stop === 'market' && !(owner.id in listed)) list(owner.id)

  let asked = false
  function lookUp() {
    if (asked) return
    asked = true
    loadMarketAccounts().then(a => { if (alive && Array.isArray(a)) known = a }).catch(() => {})
  }

  function list(account: string) {
    listed = { ...listed, [account]: undefined }
    loadMarketListing(account).then(l => { if (alive) listed = { ...listed, [account]: l } }).catch(() => {})
  }

  /**
   * Open at the step the current value (or placeholder) points to, or at the start, but
   * never past `stop`.
   */
  function openPicker() {
    open = true
    step = { kind: 'account' }
    request(async () => {
      accounts = await loadMarketAccounts()
      if (stop === 'account') return
      const text = value || placeholder || ''
      const ref = stop === 'exchange' ? parseExchangeId(text) : parseMarketId(text)
      const account = accounts.find(a => a.id === ref?.account)
      if (ref === null || account === undefined) return
      const listing = await loadMarketListing(account.id)
      const exchange = stop === 'market'
        ? listing.exchanges.find(e => e.id === ref.exchange)
        : undefined
      step = exchange
        ? { kind: 'market', account, listing, exchange }
        : { kind: 'exchange', account, listing }
    })
  }

  function close() {
    open = false
  }

  function pickAccount(account: MarketAccount) {
    if (stop === 'account') {
      setValue(account.id)
      close()
      return
    }
    request(async () => {
      step = { kind: 'exchange', account, listing: await loadMarketListing(account.id) }
    })
  }

  function pickExchange(exchange: MarketExchange) {
    if (step.kind === 'account') return
    if (stop === 'exchange') {
      setValue(formatExchangeId({ account: step.account.id, exchange: exchange.id }))
      close()
      return
    }
    step = { kind: 'market', account: step.account, listing: step.listing, exchange }
  }

  function pickMarket(market: MarketEntry) {
    if (step.kind !== 'market') return
    setValue(formatMarketId({
      account: step.account.id,
      exchange: step.exchange.id,
      market: market.id,
    }))
    dispatch('pick', market)
    close()
  }

  function backToAccounts() {
    step = { kind: 'account' }
    error = null
  }

  function backToExchanges() {
    if (step.kind === 'account') return
    step = { kind: 'exchange', account: step.account, listing: step.listing }
  }
</script>

<div class="mp">
  <div class="mp-row">
    <slot name="before" />
    <span class="mp-venue" title={named?.venue}>
      {#if named}<CatalogueIcon src={named.icon} label={named.venue} />{:else}<span class="mp-noicon" aria-hidden="true"></span>{/if}
    </span>
    <input
      {id}
      class="fi mono"
      class:words={placeholder === undefined}
      class:invalid
      type="text"
      spellcheck="false"
      autocomplete="off"
      title="Type an ID ({SHAPE[stop]}) or browse"
      placeholder={shownPlaceholder}
      {value}
      on:input={e => setValue(e.currentTarget.value)}
      on:keydown
    />
    <button
      type="button"
      class="btn mp-toggle"
      class:open
      aria-expanded={open}
      on:click={() => (open ? close() : openPicker())}
    >{open ? 'Close' : 'Browse'}</button>
    <slot name="after" />
  </div>
  {#if named}
    <div class="mp-named">{named.venue}{#if named.pair}<span class="mp-dot">·</span>{named.pair}<span class="mp-dot">·</span><span class="mp-kindname">{named.kind}</span>{/if}</div>
  {/if}

  {#if open}
    <div class="mp-panel">
      <nav class="mp-crumbs" aria-label="Market picker steps">
        {#if step.kind === 'account'}
          <span class="mp-crumb current">Exchange</span>
        {:else}
          <button type="button" class="mp-crumb" on:click={backToAccounts}>
            {step.account.name}
          </button>
          <span class="mp-sep">›</span>
          {#if step.kind === 'exchange'}
            <span class="mp-crumb current">Market type</span>
          {:else}
            <button type="button" class="mp-crumb" on:click={backToExchanges}>
              {exchangeLabel(step.exchange)}
            </button>
            <span class="mp-sep">›</span>
            <span class="mp-crumb current">Market</span>
          {/if}
        {/if}
      </nav>

      {#if error}
        <div class="mp-note mp-error">Could not load markets: {error}. You can still type the ID.</div>
      {:else if loading}
        <div class="mp-note">Loading catalogue…</div>
      {:else if step.kind === 'account'}
        {#if accounts.length === 0}
          <div class="mp-note">No account has markets in the catalogue.</div>
        {:else}
          <SearchList
            items={assetAccountsFirst(accounts, tradedBy)}
            terms={accountTerms}
            key={a => a.id}
            placeholder="Filter exchanges…"
            on:select={e => pickAccount(e.detail)}
            on:cancel={close}
            let:item
          >
            <CatalogueIcon src={item.icon} label={item.name} />
            <span class="mp-name">{item.name}</span>
            {#if item.testnet}<span class="mp-tag">testnet</span>{/if}
            <span class="mp-id">{item.id}</span>
          </SearchList>
        {/if}
      {:else if step.kind === 'exchange'}
        <SearchList
          items={assetExchangesFirst(step.listing.exchanges, asset)}
          terms={exchangeTerms}
          key={e => `${e.kind}:${e.id}`}
          placeholder="Filter market types…"
          on:select={e => pickExchange(e.detail)}
          on:cancel={close}
          let:item
        >
          <span class="mp-kind mp-kind-{item.kind}">{item.kind}</span>
          <span class="mp-name">{exchangeLabel(item)}</span>
          <span class="mp-id">{item.markets.length} markets</span>
        </SearchList>
      {:else}
        {@const assets = step.listing.assets}
        <SearchList
          items={assetMarketsFirst(step.exchange.markets, asset)}
          terms={marketTerms(assets)}
          key={m => m.id}
          placeholder="Search markets (e.g. BTC, ETH/USDC)…"
          on:select={e => pickMarket(e.detail)}
          on:cancel={close}
          let:item
        >
          <CatalogueIcon src={assets[item.base]?.icon} label={marketPair(item, assets)} />
          <span class="mp-name">{marketPair(item, assets)}</span>
          <span class="mp-desc">{assets[item.base]?.name ?? ''}</span>
          {#if hasMultiplier(item)}
            <span class="mp-tag" title="{item.multiplier} {assets[item.base]?.symbol ?? item.base} per unit">×{item.multiplier}</span>
          {/if}
          <span class="mp-id">{item.id}</span>
        </SearchList>
      {/if}
    </div>
  {/if}
</div>

<style>
  .mp-row { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
  /* The ID never grows past what reads well; its name is under it, from the input's left edge. */
  .mp-row > .fi { flex: 1 1 150px; width: auto; max-width: 22rem; min-width: 0; }
  .mp-venue { display: inline-flex; flex-shrink: 0; }
  .mp-noicon { width: 18px; height: 18px; border-radius: 50%; border: 1px dashed var(--border-strong); }
  .mp-named { font-size: var(--fs-sm); color: var(--text-2); margin-top: 4px; padding-left: 24px; }
  .mp-dot { color: var(--text-3); padding: 0 5px; }
  .mp-kindname { color: var(--text-3); }
  .mp-toggle { height: 34px; flex-shrink: 0; color: var(--text-2); }
  @media (max-width: 720px) {
    .mp-toggle { height: 40px; }
  }
  .mp-toggle:hover, .mp-toggle.open { color: var(--text); border-color: var(--border-strong); }

  .mp-panel {
    margin-top: 6px; padding: var(--s2);
    background: var(--bg); border: 1px solid var(--border-strong); border-radius: var(--r);
  }
  .mp-crumbs {
    display: flex; align-items: center; gap: var(--s1); flex-wrap: wrap;
    margin-bottom: var(--s2); font-size: var(--fs-sm);
  }
  .mp-crumb {
    padding: 2px 6px; border: none; border-radius: var(--r-sm);
    background: transparent; color: var(--accent-line);
    font-size: var(--fs-sm); cursor: pointer;
  }
  button.mp-crumb:hover { background: var(--accent-dim); }
  .mp-crumb.current { color: var(--text-2); cursor: default; font-weight: 600; }
  .mp-sep { color: var(--text-3); }

  .mp-note { padding: 6px var(--s2); font-size: var(--fs-sm); color: var(--text-3); }
  .mp-error { color: var(--red); }

  .mp-name { font-weight: 600; white-space: nowrap; }
  .mp-desc { min-width: 0; color: var(--text-3); font-size: var(--fs-sm); }
  .mp-id {
    margin-left: auto; padding-left: var(--s2); flex-shrink: 0;
    font-family: var(--mono); font-size: var(--fs-label); color: var(--text-3);
  }
  .mp-tag {
    padding: 0 5px; border-radius: var(--r-sm);
    background: var(--yellow-dim); color: var(--yellow); font-size: 10px; font-weight: 600;
  }
  .mp-kind {
    width: 40px; padding: 1px 0; border-radius: var(--r-sm); text-align: center; flex-shrink: 0;
    font-family: var(--mono); font-size: 9.5px; font-weight: 700; text-transform: uppercase;
  }
  .mp-kind-spot { background: var(--blue-dim); color: var(--blue); }
  .mp-kind-margin { background: var(--cyan-dim); color: var(--cyan); }
  .mp-kind-perp { background: var(--purple-dim); color: var(--purple); }
</style>
