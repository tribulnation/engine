<!-- Sim page, Faults tab: preset toggles per account and market, a custom fault form, and the active rules. -->
<script lang="ts">
  import * as api from '$lib/api'
  import {
    FAULT_PRESETS, fmtAt, faultParams, faultScope, presetFault, presetLabel, simInfo, simState,
  } from '$lib/sim'
  import type { FaultData, FaultKind, FaultPreset, FaultReq, FaultSpec, StreamName } from '$lib/sim'

  const accountPresets = FAULT_PRESETS.filter(p => p.scope === 'account')
  const marketPresets = FAULT_PRESETS.filter(p => p.scope === 'market')
  const KINDS: FaultKind[] = ['latency', 'ambiguous', 'reject', 'rate_limit', 'partial', 'stall', 'drop', 'trades_lag', 'read_lag', 'outage']
  /** What each kind does, from `sim.faults`. */
  const KIND_HINTS: Record<FaultKind, string> = {
    latency: 'Calls take longer: held back before they apply (request) or before they answer (response).',
    ambiguous: 'The call raises a timeout and may or may not have applied.',
    reject: 'Placements are refused by the venue.',
    rate_limit: 'The call is rate limited; nothing applies.',
    partial: 'Immediate orders fill only a fraction of what the book would give.',
    stall: 'The stream holds its messages back for a while.',
    drop: 'The stream is cut; subscribers get a network error.',
    trades_lag: 'Fills reach the trades stream late.',
    read_lag: 'Reads answer as of some seconds ago.',
    outage: 'Every call fails with a network error and the streams cut out.',
  }

  let toggleError = ''
  let pending: Record<string, boolean> = {}

  $: faults = $simState?.faults ?? []
  $: accounts = $simState?.accounts ?? []
  /** Rules by label: a preset cell is on while its label has one. */
  $: byLabel = faults.reduce(
    (m, f) => f.label ? m.set(f.label, [...(m.get(f.label) ?? []), f]) : m,
    new Map<string, FaultData[]>(),
  )

  async function toggle(p: FaultPreset, account: string, market: string | null) {
    const label = presetLabel(p, market ?? account)
    const on = byLabel.get(label) ?? []
    pending = { ...pending, [label]: true }
    toggleError = ''
    try {
      if (on.length) await Promise.all(on.map(f => api.removeFault(f.id)))
      else await api.addFault(presetFault(p, account, market), label)
    } catch (e) {
      toggleError = api.describeError(e)
    } finally {
      pending = { ...pending, [label]: false }
    }
  }

  // ── custom form ──
  let kind: FaultKind = 'latency'
  let account = ''
  let market = ''
  let method = ''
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
  let formError = ''
  let adding = false

  $: marketChoices = (account ? accounts.filter(a => a.id === account) : accounts).flatMap(a => a.markets)
  $: if (market && !marketChoices.includes(market)) market = ''
  $: usesSeconds = ['latency', 'stall', 'trades_lag', 'read_lag'].includes(kind)
  $: usesStream = kind === 'stall' || kind === 'drop' || kind === 'outage'

  /** The fault as typed: only the fields that matter for its kind and differ from the defaults. */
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

  async function add() {
    adding = true
    formError = ''
    try {
      await api.addFault(typed(), label.trim() || null)
      label = ''
    } catch (e) {
      formError = api.describeError(e)
    } finally {
      adding = false
    }
  }

  let removing: Record<number, boolean> = {}
  async function remove(id: number) {
    removing = { ...removing, [id]: true }
    try {
      await api.removeFault(id)
    } catch (e) {
      toggleError = api.describeError(e)
    } finally {
      removing = { ...removing, [id]: false }
    }
  }
</script>

<section class="sec">
  <div class="sec-hdr">
    <span class="label">Presets</span>
    <span class="hint">Click a cell to add or remove that fault; hover a column for what it does.</span>
  </div>
  <div class="scroll">
    <table class="grid">
      <thead>
        <tr>
          <th></th>
          {#each FAULT_PRESETS as p (p.name)}<th title={p.hint}>{p.name}</th>{/each}
        </tr>
      </thead>
      <tbody>
        {#each accounts as a (a.id)}
          <tr class="acct">
            <th class="mono">{a.id}</th>
            {#each accountPresets as p (p.name)}
              {@const l = presetLabel(p, a.id)}
              <td><button class="cell" class:on={byLabel.has(l)} disabled={pending[l]} title="{p.hint} ({a.id})" aria-pressed={byLabel.has(l)} on:click={() => toggle(p, a.id, null)}>{byLabel.has(l) ? 'on' : 'off'}</button></td>
            {/each}
            {#each marketPresets as p (p.name)}<td></td>{/each}
          </tr>
          {#each a.markets as m (m)}
            <tr>
              <th class="mono sub">{m}</th>
              {#each accountPresets as p (p.name)}<td></td>{/each}
              {#each marketPresets as p (p.name)}
                {@const l = presetLabel(p, m)}
                <td><button class="cell" class:on={byLabel.has(l)} disabled={pending[l]} title="{p.hint} ({m})" aria-pressed={byLabel.has(l)} on:click={() => toggle(p, a.id, m)}>{byLabel.has(l) ? 'on' : 'off'}</button></td>
              {/each}
            </tr>
          {/each}
        {/each}
      </tbody>
    </table>
  </div>
  {#if toggleError}<div class="ferr">{toggleError}</div>{/if}
</section>

<section class="sec">
  <div class="sec-hdr"><span class="label">Rules</span><span class="count">{faults.length}</span></div>
  {#if faults.length}
    <div class="scroll">
      <table class="table rules">
        <thead><tr><th>id</th><th>label</th><th>kind</th><th>scope</th><th>parameters</th><th>applied</th><th>state</th><th></th></tr></thead>
        <tbody>
          {#each faults as f (f.id)}
            <tr class:spent={!f.live}>
              <td class="mono">#{f.id}</td>
              <td class="mono lbl">{f.label ?? 'config'}</td>
              <td><span class="chip c-yellow" title={KIND_HINTS[f.fault.kind]}>{f.fault.kind}</span></td>
              <td class="mono">{faultScope(f.fault)}</td>
              <td class="mono">{faultParams(f.fault) || '—'}</td>
              <td class="mono">{f.applied}</td>
              <td title="added {fmtAt(f.added_at)}"><span class="chip" class:c-green={f.live}>{f.live ? 'live' : 'spent'}</span></td>
              <td><button class="btn small ghost" disabled={removing[f.id]} on:click={() => remove(f.id)} aria-label="Remove #{f.id}">Remove</button></td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {:else}
    <div class="none">No fault rules: the venue behaves.</div>
  {/if}
</section>

<section class="sec">
  <div class="sec-hdr"><span class="label">Custom fault</span><span class="hint">{KIND_HINTS[kind]}</span></div>
  <form class="form" on:submit|preventDefault={add}>
    <label class="field"><span class="label">kind</span>
      <select class="fs small" bind:value={kind}>{#each $simInfo?.fault_kinds ?? KINDS as k (k)}<option value={k}>{k}</option>{/each}</select>
    </label>
    <label class="field"><span class="label">account</span>
      <select class="fs small" bind:value={account}><option value="">any</option>{#each accounts as a (a.id)}<option value={a.id}>{a.id}</option>{/each}</select>
    </label>
    <label class="field"><span class="label">market</span>
      <select class="fs small" bind:value={market}><option value="">any</option>{#each marketChoices as m (m)}<option value={m}>{m}</option>{/each}</select>
    </label>
    <label class="field"><span class="label">method</span>
      <select class="fs small" bind:value={method}><option value="">any</option>{#each $simInfo?.methods ?? [] as m (m)}<option value={m}>{m}</option>{/each}</select>
    </label>
    {#if usesStream}
      <label class="field"><span class="label">stream</span>
        <select class="fs small" bind:value={stream}><option value="">both</option><option value="depth">depth</option><option value="trades">trades</option></select>
      </label>
    {/if}
    <label class="field" title="Per call, or per stream message"><span class="label">probability</span><input class="fi mono small" inputmode="decimal" bind:value={probability} /></label>
    <label class="field" title="At most this many applications; empty: no limit"><span class="label">count</span><input class="fi mono small" inputmode="numeric" placeholder="∞" bind:value={count} /></label>
    <label class="field" title="Seconds after the fault is added"><span class="label">start (s)</span><input class="fi mono small" inputmode="decimal" bind:value={start} /></label>
    <label class="field" title="Seconds active from start; empty: until removed"><span class="label">duration (s)</span><input class="fi mono small" inputmode="decimal" placeholder="∞" bind:value={duration} /></label>
    {#if usesSeconds}
      <label class="field"><span class="label">seconds</span><input class="fi mono small" inputmode="decimal" bind:value={seconds} /></label>
    {/if}
    {#if kind === 'latency'}
      <label class="field" title="Uniform ± seconds"><span class="label">jitter (s)</span><input class="fi mono small" inputmode="decimal" bind:value={jitter} /></label>
      <label class="field"><span class="label">phase</span>
        <select class="fs small" bind:value={phase}><option value="request">request</option><option value="response">response</option></select>
      </label>
    {:else if kind === 'ambiguous'}
      <label class="field" title="Whether the call took effect; cancel applies only the cancel step of a replace"><span class="label">applied</span>
        <select class="fs small" bind:value={applied}>{#each ['random', 'yes', 'no', 'cancel'] as a (a)}<option value={a}>{a}</option>{/each}</select>
      </label>
      {#if applied === 'yes'}
        <label class="field" title="Seconds after the error until the call lands"><span class="label">lands after (s)</span><input class="fi mono small" inputmode="decimal" bind:value={appliedAfter} /></label>
      {/if}
    {:else if kind === 'partial'}
      <label class="field" title="Share of what an immediate order would fill"><span class="label">fraction</span><input class="fi mono small" inputmode="decimal" bind:value={fraction} /></label>
    {/if}
    <label class="field wide"><span class="label">label</span><input class="fi mono small" placeholder="optional" bind:value={label} /></label>
    <div class="actions">
      <button class="btn small primary" disabled={adding}>{adding ? 'Adding…' : 'Add fault'}</button>
    </div>
  </form>
  {#if formError}<div class="ferr">{formError}</div>{/if}
</section>

<style>
  .sec { margin-bottom: var(--s5); }
  .sec-hdr { display: flex; align-items: baseline; flex-wrap: wrap; gap: var(--s2); margin-bottom: var(--s2); }
  .hint, .none { font-size: var(--fs-sm); color: var(--text-3); }
  .scroll { overflow-x: auto; }

  .grid { border-collapse: separate; border-spacing: 2px; font-size: var(--fs-sm); }
  .grid thead th { font-size: var(--fs-label); font-weight: 600; color: var(--text-2); padding: 0 var(--s1) var(--s1); white-space: nowrap; cursor: help; }
  .grid tbody th { text-align: left; font-size: var(--fs-sm); font-weight: 600; padding-right: var(--s3); white-space: nowrap; }
  .grid tbody th.sub { font-weight: 400; color: var(--text-2); padding-left: var(--s3); }
  .grid tr.acct th { padding-top: var(--s2); }
  .cell {
    width: 100%; min-width: 58px; height: 24px; border-radius: var(--r-sm);
    background: var(--surface); border: 1px solid var(--border); color: var(--text-3);
    font-family: var(--mono); font-size: var(--fs-label); cursor: pointer;
  }
  .cell:hover:not(:disabled) { border-color: var(--border-strong); color: var(--text); }
  .cell.on { background: var(--yellow-dim); border-color: color-mix(in srgb, var(--yellow) 55%, transparent); color: var(--yellow); font-weight: 700; }
  .cell:disabled { opacity: .5; cursor: wait; }

  .rules td { vertical-align: middle; }
  .rules .lbl { color: var(--text-2); max-width: 260px; overflow-wrap: anywhere; }
  .rules tr.spent td { opacity: .55; }

  .form { display: grid; grid-template-columns: repeat(auto-fill, minmax(130px, 1fr)); gap: var(--s2) var(--s3); max-width: 900px; }
  .field { display: flex; flex-direction: column; gap: 2px; }
  .field.wide { grid-column: span 2; }
  .fi.small, .fs.small { height: 26px; padding: 0 var(--s2); font-size: var(--fs-sm); }
  .actions { display: flex; align-items: flex-end; }
</style>
