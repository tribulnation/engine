<!-- A fault of one's own: any kind, on any account, market or call, with only the settings that kind uses. -->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import * as api from '$lib/api'
  import { FAULT_KINDS, simInfo, simState } from '$lib/sim'
  import type { FaultData, FaultKind, FaultReq, FaultSpec, StreamName } from '$lib/sim'
  import Dialog from '$lib/ui/Dialog.svelte'
  import Menu from '$lib/ui/Menu.svelte'
  import SegmentedFilter from '$lib/ui/SegmentedFilter.svelte'
  import { reveal } from './reveal'

  const dispatch = createEventDispatcher<{ close: void, added: FaultData }>()

  const ANY = ''
  const KINDS = Object.keys(FAULT_KINDS) as FaultKind[]

  let kind: FaultKind = 'latency'
  let account = ANY
  let market = ANY
  let method = ANY
  let stream: StreamName | '' = ''
  let probability = '1'
  let count = ''
  let start = '0'
  let duration = ''
  let seconds = '1'
  let jitter = '0'
  let phase: FaultSpec['phase'] = 'request'
  let applied: FaultSpec['applied'] = 'random'
  let appliedAfter = '0'
  let fraction = '0.5'
  let label = ''
  /** What a fault added here is listed as when it was given no label */
  const BY_HAND = 'added by hand'
  let error = ''
  let busy = false

  $: accounts = $simState?.accounts ?? []
  $: markets = (account ? accounts.filter(a => a.id === account) : accounts).flatMap(a => a.markets)
  $: if (market && !markets.includes(market)) market = ANY
  $: kinds = $simInfo?.fault_kinds ?? KINDS
  $: usesSeconds = ['latency', 'stall', 'trades_lag', 'read_lag'].includes(kind)
  $: usesStream = kind === 'stall' || kind === 'drop' || kind === 'outage'

  const words = (k: string) => k.replace(/_/g, ' ')
  const pick = (ids: string[], current: string, any: string) => [{ id: ANY, label: any, checked: current === ANY }, ...ids.map(id => ({ id, label: id, checked: current === id }))]

  /** The fault as filled in: only the fields its kind uses and that differ from the engine's defaults. */
  function typed(): FaultReq {
    const f: FaultReq = { kind }
    if (account) f.account = account
    if (market) f.market = market
    if (method) f.method = method
    if (stream && usesStream) f.stream = stream
    if (Number(probability) !== 1) f.probability = Number(probability)
    if (count.trim()) f.count = Number(count)
    if (Number(start)) f.start = Number(start)
    if (duration.trim()) f.duration = Number(duration)
    if (usesSeconds) f.seconds = Number(seconds)
    if (kind === 'latency') Object.assign(f, { jitter: Number(jitter), phase })
    if (kind === 'ambiguous') Object.assign(f, { applied, applied_after: Number(appliedAfter) })
    if (kind === 'partial') f.fraction = fraction.trim()
    return f
  }

  /** What is wrong with the numbers typed, if anything. */
  function wrong(): string {
    const chance = Number(probability)
    if (!(chance > 0 && chance <= 1)) return 'The chance per call must be above 0 and at most 1: 0.5 is half the calls.'
    if (count.trim() && !(Number.isInteger(Number(count)) && Number(count) > 0)) return '“At most” must be a whole number of times, or empty for no limit.'
    if (!(Number(start) >= 0)) return '“Starts in” must be a number of seconds, 0 or more.'
    if (duration.trim() && !(Number(duration) > 0)) return '“Lasts” must be a number of seconds above 0, or empty.'
    if (usesSeconds && !(Number(seconds) >= 0)) return 'The delay must be a number of seconds, 0 or more.'
    if (kind === 'partial' && !(Number(fraction) >= 0 && Number(fraction) <= 1)) return 'The share that fills must be between 0 and 1.'
    return ''
  }

  async function add() {
    if (busy) return
    error = wrong()
    if (error) return
    busy = true
    try {
      // A fault without a label is one the config declares: one added here always has one.
      dispatch('added', await api.addFault(typed(), label.trim() || BY_HAND))
    } catch (e) {
      error = api.describeError(e)
    } finally {
      busy = false
    }
  }
</script>

<Dialog title="Add a fault" icon="lightning" width={600} closable={!busy} on:close={() => dispatch('close')}>
  <form id="fault-form" on:submit|preventDefault={add}>
    <fieldset>
      <legend>What goes wrong</legend>
      <div class="line">
        <Menu label="Kind of fault" text="Kind: {words(kind)}" items={kinds.map(k => ({ id: k, label: words(k), checked: k === kind }))} on:select={e => { kind = kinds.find(k => k === e.detail) ?? kind }} />
        <p class="means">{FAULT_KINDS[kind]}</p>
      </div>
      <div class="fields">
        {#if usesSeconds}
          <label><span class="fl">{kind === 'latency' ? 'Delay' : kind === 'stall' ? 'Held back for' : 'Late by'}</span><span class="fi-num has-unit"><input class="fi mono" inputmode="decimal" bind:value={seconds} /><span class="fi-unit">s</span></span></label>
        {/if}
        {#if kind === 'latency'}
          <label><span class="fl">Give or take</span><span class="fi-num has-unit"><input class="fi mono" inputmode="decimal" bind:value={jitter} /><span class="fi-unit">s</span></span></label>
        {:else if kind === 'partial'}
          <label><span class="fl">Share that fills <span class="fl-hint">0 to 1</span></span><input class="fi mono" inputmode="decimal" bind:value={fraction} /></label>
        {:else if kind === 'ambiguous' && applied === 'yes'}
          <label><span class="fl">Lands after</span><span class="fi-num has-unit"><input class="fi mono" inputmode="decimal" bind:value={appliedAfter} /><span class="fi-unit">s</span></span></label>
        {/if}
      </div>
      {#if kind === 'latency'}
        <div class="choice"><span class="fl">The call is held back</span>
          <SegmentedFilter label="When the call is held back" bind:value={phase} options={[{ id: 'request', label: 'Before it applies' }, { id: 'response', label: 'Before it answers' }]} />
        </div>
      {:else if kind === 'ambiguous'}
        <div class="choice"><span class="fl">Did the call apply?</span>
          <SegmentedFilter label="Whether the call applied" bind:value={applied} options={[{ id: 'random', label: 'Random' }, { id: 'yes', label: 'Yes' }, { id: 'no', label: 'No' }, { id: 'cancel', label: 'Only the cancel' }]} />
        </div>
      {/if}
    </fieldset>

    <fieldset>
      <legend>Where</legend>
      <div class="line">
        <Menu label="Account" text="Account: {account || 'any'}" items={pick(accounts.map(a => a.id), account, 'Any account')} on:select={e => { account = e.detail }} />
        <Menu label="Market" text="Market: {market || 'any'}" items={pick(markets, market, 'Any market')} on:select={e => { market = e.detail }} />
        <Menu label="Call" text="Call: {method || 'any'}" items={pick($simInfo?.methods ?? [], method, 'Any call')} on:select={e => { method = e.detail }} />
      </div>
      {#if usesStream}
        <div class="choice"><span class="fl">Stream</span>
          <SegmentedFilter label="Stream" bind:value={stream} options={[{ id: '', label: 'Both' }, { id: 'depth', label: 'Depth' }, { id: 'trades', label: 'Trades' }]} />
        </div>
      {/if}
    </fieldset>

    <fieldset>
      <legend>When</legend>
      <div class="fields">
        <label><span class="fl">Chance per call <span class="fl-hint">0 to 1</span></span><input class="fi mono" inputmode="decimal" bind:value={probability} /></label>
        <label><span class="fl">At most</span><span class="fi-num has-unit"><input class="fi mono words" inputmode="numeric" placeholder="no limit" bind:value={count} /><span class="fi-unit">times</span></span></label>
        <label><span class="fl">Starts in</span><span class="fi-num has-unit"><input class="fi mono" inputmode="decimal" bind:value={start} /><span class="fi-unit">s</span></span></label>
        <label><span class="fl">Lasts</span><span class="fi-num has-unit"><input class="fi mono words" inputmode="decimal" placeholder="no end" bind:value={duration} /><span class="fi-unit">s</span></span></label>
      </div>
    </fieldset>

    <label class="name"><span class="fl">Label <span class="fl-hint">optional, to tell it apart in the list</span></span><input class="fi" autocomplete="off" bind:value={label} /></label>
    {#if error}<p class="failed" role="alert" use:reveal>{error}</p>{/if}
  </form>
  <svelte:fragment slot="footer">
    <button type="button" class="btn" disabled={busy} on:click={() => dispatch('close')}>Cancel</button>
    <button class="btn primary" form="fault-form" aria-busy={busy}>Add fault</button>
  </svelte:fragment>
</Dialog>

<style>
  fieldset { border: 0; min-width: 0; margin-bottom: 18px; }
  legend { font-family: var(--font-data); font-size: 10.5px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted-2); margin-bottom: 8px; }
  .line { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; }
  .means { flex: 1 1 220px; font-size: 12.5px; color: var(--muted); }
  .fields { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px 12px; margin-top: 10px; }
  .fields:empty { display: none; }
  .fields label { min-width: 0; display: block; }
  .choice { margin-top: 10px; }
  .choice .fl { display: block; }
  .name { display: block; }
  .failed { margin-top: 12px; padding: 8px 10px; border-radius: var(--radius); background: var(--red-soft); color: var(--red-text); font-size: 12.5px; overflow-wrap: anywhere; }
  @media (max-width: 768px) {
    .fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
</style>
