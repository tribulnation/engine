<!-- Sim, Faults: every fault that is set with how often it has applied, and the way to take it off; under them the
     ready-made faults to switch on for an account or a market. "Custom fault" opens the form for one of your own. -->
<script lang="ts">
  import * as api from '$lib/api'
  import { FAULT_KINDS, FAULT_PRESETS, faultParams, patchSim, presetFault, presetLabel, simState } from '$lib/sim'
  import type { FaultData, FaultPreset } from '$lib/sim'
  import Mark from '$lib/ui/Mark.svelte'
  import Menu from '$lib/ui/Menu.svelte'
  import Table from '$lib/ui/Table.svelte'
  import { T } from '$lib/ui/motion'
  import { toast } from '$lib/ui/toast'
  import FaultDialog from './FaultDialog.svelte'
  import SimMarket from './SimMarket.svelte'
  import { reveal } from './reveal'

  const COLUMNS = [
    { label: 'Fault', width: '26%' }, { label: 'Where' }, { label: 'Settings', width: '26%' },
    { label: 'Applied', align: 'right' as const, width: '100px' }, { label: 'Remove', hidden: true, width: '96px' },
  ]
  const accountPresets = FAULT_PRESETS.filter(p => p.scope === 'account')
  const marketPresets = FAULT_PRESETS.filter(p => p.scope === 'market')

  /** Preset switches whose call is on its way, by label */
  let pending: Record<string, boolean> = {}
  let removing: Record<number, boolean> = {}
  let clearing = false
  let error = ''
  let adding = false
  /** The fault just added by hand: highlighted once in the list */
  let fresh: number | null = null

  $: faults = $simState?.faults ?? []
  $: accounts = $simState?.accounts ?? []
  $: at = $simState?.at ?? 0
  /** Faults by label: a preset is on while its label has one. */
  $: byLabel = faults.reduce((m, f) => f.label ? m.set(f.label, [...(m.get(f.label) ?? []), f]) : m, new Map<string, FaultData[]>())

  const words = (k: string) => k.replace(/_/g, ' ')

  function put(f: FaultData) {
    patchSim(s => ({ ...s, faults: [...s.faults.filter(x => x.id !== f.id), f] }))
  }

  function drop(ids: number[]) {
    patchSim(s => ({ ...s, faults: s.faults.filter(f => !ids.includes(f.id)) }))
  }

  async function toggle(p: FaultPreset, account: string, market: string | null) {
    const label = presetLabel(p, market ?? account)
    if (pending[label]) return
    const on = byLabel.get(label) ?? []
    pending = { ...pending, [label]: true }
    error = ''
    try {
      if (on.length) {
        await Promise.all(on.map(f => api.removeFault(f.id)))
        drop(on.map(f => f.id))
      } else {
        put(await api.addFault(presetFault(p, account, market), label))
      }
    } catch (e) {
      error = `Could not switch ${p.name} ${on.length ? 'off' : 'on'} for ${market ?? account}: ${api.describeError(e)}`
    } finally {
      pending = { ...pending, [label]: false }
    }
  }

  /** Set faults again as they were; each gets a new id and starts counting from zero. */
  async function restore(list: FaultData[]) {
    for (const f of list) put(await api.addFault(f.fault, f.label))
  }

  async function remove(f: FaultData) {
    removing = { ...removing, [f.id]: true }
    error = ''
    try {
      await api.removeFault(f.id)
      drop([f.id])
      toast(`Removed the ${words(f.fault.kind)} fault`, { undo: () => restore([f]) })
    } catch (e) {
      error = `Could not remove the ${words(f.fault.kind)} fault: ${api.describeError(e)}`
    } finally {
      removing = { ...removing, [f.id]: false }
    }
  }

  async function removeAll() {
    const had = faults
    clearing = true
    error = ''
    try {
      await api.clearFaults()
      drop(had.map(f => f.id))
      toast(`Removed ${had.length === 1 ? 'the fault' : `all ${had.length} faults`}`, { undo: () => restore(had) })
    } catch (e) {
      error = `Could not remove the faults: ${api.describeError(e)}`
    } finally {
      clearing = false
    }
  }

  function added(f: FaultData) {
    adding = false
    put(f)
    fresh = f.id
    setTimeout(() => { if (fresh === f.id) fresh = null }, T.flash)
  }

  /** Where a fault's label comes from, in words. */
  function origin(f: FaultData): string {
    return f.label === null ? 'from the config' : f.label.startsWith('preset:') ? 'preset' : f.label
  }

  /** Not live: it has not started yet, or it is over. */
  function idle(f: FaultData, now: number): string {
    const starts = f.added_at + f.fault.start
    return now < starts ? `starts at t+${Math.ceil(starts)} s` : 'spent'
  }

  const menuItems = (presets: FaultPreset[], target: string) => presets.map(p => ({ id: p.name, label: p.name, checked: byLabel.has(presetLabel(p, target)) }))
  const onNames = (presets: FaultPreset[], target: string) => presets.filter(p => byLabel.has(presetLabel(p, target))).map(p => p.name)
</script>

{#if faults.length === 0}
  <p class="none">No fault is set.</p>
{:else}
  <Table columns={COLUMNS} label="Faults set">
    {#each faults as f (f.id)}
      <tr class="row" class:spent={!f.live}>
        <td class="c-what">
          <div class="ident" class:value-changed={fresh === f.id}>
            {#if f.live}<Mark kind="warn" label="live" />{:else}<Mark kind="stop" label={idle(f, at)} />{/if}
            <div>
              <span class="kind" title={FAULT_KINDS[f.fault.kind]}>{words(f.fault.kind)}</span>
              <div class="sub" title={f.label ? `#${f.id} ${f.label}` : `#${f.id}`}>{f.live ? origin(f) : idle(f, at)}</div>
            </div>
          </div>
        </td>
        <td class="c-full">
          <div class="where">
            {#if f.fault.market}<SimMarket id={f.fault.market} />{:else if f.fault.account}<span class="aname">{f.fault.account}</span>{:else}everywhere{/if}
            {#if f.fault.method || f.fault.stream}<span class="mono call">{[f.fault.method, f.fault.stream && `${f.fault.stream} stream`].filter(Boolean).join(' · ')}</span>{/if}
          </div>
        </td>
        <td class="c-full set">{faultParams(f.fault) || 'every call, until removed'}</td>
        <td class="c-side r"><span class="number">{f.applied}<span class="number-unit">{f.applied === 1 ? 'time' : 'times'}</span></span></td>
        <td class="act"><button class="btn small" aria-busy={removing[f.id]} aria-label="Remove the {words(f.fault.kind)} fault #{f.id}" on:click={() => remove(f)}>Remove</button></td>
      </tr>
    {/each}
  </Table>
{/if}
<div class="tools">
  <button class="btn" on:click={() => { adding = true }}>Custom fault</button>
  {#if faults.length}<button class="btn" aria-busy={clearing} on:click={removeAll}>Remove all</button>{/if}
</div>
{#if error}<p class="failed" role="alert" use:reveal>{error}</p>{/if}

<section class="block" aria-labelledby="sim-presets">
  <h2 id="sim-presets">Switch on</h2>
  <div class="scroll only-desktop">
    <table class="matrix" aria-label="Ready-made faults by account and market">
      <thead>
        <tr>
          <th scope="col"><span class="sr-only">Account or market</span></th>
          {#each FAULT_PRESETS as p (p.name)}<th scope="col" title={p.hint}>{p.name}</th>{/each}
        </tr>
      </thead>
      <tbody>
        {#each accounts as a (a.id)}
          <tr class="acct">
            <th scope="row"><span class="aname">{a.id}</span></th>
            {#each accountPresets as p (p.name)}
              {@const l = presetLabel(p, a.id)}
              <td><button class="cell" class:on={byLabel.has(l)} class:wait={pending[l]} aria-pressed={byLabel.has(l)} aria-label="{p.name} on {a.id}" title={p.hint} on:click={() => toggle(p, a.id, null)}>{byLabel.has(l) ? 'on' : ''}</button></td>
            {/each}
            <td colspan={marketPresets.length}></td>
          </tr>
          {#each a.markets as m (m)}
            <tr>
              <th scope="row" class="mkt"><SimMarket id={m} /></th>
              <td colspan={accountPresets.length}></td>
              {#each marketPresets as p (p.name)}
                {@const l = presetLabel(p, m)}
                <td><button class="cell" class:on={byLabel.has(l)} class:wait={pending[l]} aria-pressed={byLabel.has(l)} aria-label="{p.name} on {m}" title={p.hint} on:click={() => toggle(p, a.id, m)}>{byLabel.has(l) ? 'on' : ''}</button></td>
              {/each}
            </tr>
          {/each}
        {/each}
      </tbody>
    </table>
  </div>

  <div class="targets only-phone">
    {#each accounts as a (a.id)}
      <div class="target acct" role="group" aria-label="The account {a.id}">
        <div class="who"><span class="aname">{a.id}</span><span class="tags">{onNames(accountPresets, a.id).join(', ')}</span></div>
        <Menu label="Faults on the account {a.id}" text="Faults" items={menuItems(accountPresets, a.id)} on:select={e => { const p = accountPresets.find(x => x.name === e.detail); if (p) toggle(p, a.id, null) }} />
      </div>
      {#each a.markets as m (m)}
        <div class="target" role="group" aria-label={m}>
          <div class="who"><SimMarket id={m} /><span class="tags">{onNames(marketPresets, m).join(', ')}</span></div>
          <Menu label="Faults on {m}" text="Faults" items={menuItems(marketPresets, m)} on:select={e => { const p = marketPresets.find(x => x.name === e.detail); if (p) toggle(p, a.id, m) }} />
        </div>
      {/each}
    {/each}
  </div>


  <details>
    <summary>What each fault does</summary>
    <dl>
      {#each FAULT_PRESETS as p (p.name)}<dt>{p.name}</dt><dd>{p.hint}</dd>{/each}
    </dl>
  </details>
</section>

{#if adding}<FaultDialog on:close={() => { adding = false }} on:added={e => added(e.detail)} />{/if}

<style>
  .aname { font-family: var(--font-data); font-size: 13px; font-weight: 600; }
  .none { padding: 12px 8px; border-bottom: 1px solid var(--border-soft); font-size: 13px; color: var(--muted); }
  .tools { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }
  .block { margin-top: 32px; }
  h2 { margin-bottom: 8px; font-size: 12.5px; font-weight: 500; color: var(--muted); }
  .ident { display: flex; align-items: flex-start; gap: 12px; }
  .ident :global(.mark) { margin-top: 3px; }
  .kind { font-family: var(--font-data); font-size: 13px; font-weight: 600; }
  .scroll { overflow-x: auto; }
  .matrix { border-collapse: separate; border-spacing: 4px 4px; margin: 0 -4px; font-size: 13px; }
  .matrix thead th {
    padding: 0 4px 4px; font-family: var(--font-data); font-size: 10px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase;
    color: var(--muted-2); white-space: nowrap; text-align: center; cursor: help;
  }
  .matrix tbody th { text-align: left; font-weight: 400; padding-right: 20px; white-space: nowrap; }
  .matrix tbody th.mkt { padding-left: 24px; }
  /* A market keeps to one line: the table scrolls sideways before a name is broken in two. */
  .matrix tbody th.mkt :global(.mk) { flex-wrap: nowrap; }
  .matrix tr.acct th { padding-top: 10px; }
  .matrix tr.acct td { padding-top: 10px; }
  .cell {
    display: block; width: 100%; min-width: 64px; height: 28px; border: 1px solid var(--border); border-radius: var(--radius);
    font-family: var(--font-data); font-size: 10.5px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: var(--yellow-text);
    transition: background-color var(--t-fast), border-color var(--t-fast);
  }
  .cell:hover { border-color: var(--border-2); background: var(--surface-2); }
  .cell.on { background: var(--yellow-soft); border-color: color-mix(in srgb, var(--yellow) 55%, transparent); }
  .cell.wait { opacity: 0.5; pointer-events: none; }

  .targets { border-top: 1px solid var(--border); }
  .target { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 0 8px 16px; border-bottom: 1px solid var(--border-soft); }
  .target.acct { padding-left: 0; }
  .who { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; min-width: 0; }
  .tags { font-size: 12px; color: var(--yellow-text); }

  .failed { margin-top: 10px; font-size: 12.5px; color: var(--red-text); overflow-wrap: anywhere; }
  details { margin-top: 12px; font-size: 12.5px; color: var(--muted); }
  summary { cursor: pointer; width: fit-content; min-height: 24px; }
  summary:hover { color: var(--text); }
  dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 4px 16px; margin-top: 6px; max-width: 80ch; }
  dt { font-family: var(--font-data); font-size: 12px; color: var(--text-soft); }

  .spent { color: var(--muted); }
  .where { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; }
  .call { font-size: 12px; color: var(--muted); }
  .set { font-size: 12.5px; color: var(--text-soft); }
  .spent .set { color: var(--muted); }
  @media (max-width: 768px) {
    summary { padding: 10px 0; min-height: 40px; }
    /* Where the fault applies under its kind, beside the Remove button; its settings below. */
    tr.row td.c-full { padding-left: 0; }
    tr.row td.c-full:has(.where) { grid-column: 1; }
    tr.row td.act { grid-column: 2; grid-row: 2; padding-left: 0; justify-self: end; }
    dl { grid-template-columns: 1fr; gap: 0; }
    dd { margin-bottom: 8px; }
  }
</style>
