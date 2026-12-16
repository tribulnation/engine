<!-- Sim page, Checks tab: the live invariants since the last reset, then the event log. -->
<script lang="ts">
  import * as api from '$lib/api'
  import { fmtAt, simChecks } from '$lib/sim'
  import type { CheckName, ChecksConfigReq } from '$lib/sim'
  import SimEventLog from './SimEventLog.svelte'

  let open = new Set<CheckName>()
  let editing = false
  let configText = ''
  let busy = false
  let error = ''

  $: checks = $simChecks?.checks ?? []

  function toggle(name: CheckName) {
    const next = new Set(open)
    if (next.has(name)) next.delete(name)
    else next.add(name)
    open = next
  }

  function edit() {
    editing = !editing
    if (editing) configText = JSON.stringify($simChecks?.config ?? {}, null, 2)
  }

  async function reset() {
    error = ''
    let config: ChecksConfigReq | undefined
    if (editing) {
      try {
        config = JSON.parse(configText) as ChecksConfigReq
      } catch (e) {
        error = `Config is not valid JSON: ${api.describeError(e)}`
        return
      }
    }
    busy = true
    try {
      await api.resetChecks(config)
      editing = false
    } catch (e) {
      error = api.describeError(e)
    } finally {
      busy = false
    }
  }
</script>

<section class="sec">
  <div class="sec-hdr">
    <span class="label">Invariants</span>
    {#if $simChecks}
      <span class="hint">over everything since {$simChecks.since ? fmtAt($simChecks.since) : 'the start'}; every {$simChecks.config.interval} s</span>
    {/if}
    <div class="spacer"></div>
    <button class="btn small ghost" on:click={edit} aria-expanded={editing}>{editing ? 'Keep config' : 'Edit config'}</button>
    <button class="btn small" disabled={busy} on:click={reset} title="Count violations from now on">{busy ? 'Resetting…' : 'Reset checks'}</button>
  </div>

  {#if editing}
    <div class="config">
      <textarea class="pre cfg" spellcheck="false" bind:value={configText} aria-label="Checks config (JSON)"></textarea>
      <div class="hint">Sent as the reset's body (<span class="mono">[sim.checks]</span>): groups, limits as [max_long, max_short], settle_within, track_within, interval.</div>
    </div>
  {/if}
  {#if error}<div class="ferr">{error}</div>{/if}

  {#if !$simChecks}
    <div class="none">No evaluation yet.</div>
  {:else}
    <div class="checks">
      {#each checks as c (c.name)}
        <div class="check" class:fail={c.status === 'fail'}>
          <button class="head" on:click={() => toggle(c.name)} aria-expanded={open.has(c.name)} disabled={!c.violations.length}>
            <span class="chip" class:c-green={c.status === 'pass'} class:c-red={c.status === 'fail'}>{c.status}</span>
            <span class="name">{c.label}</span>
            <span class="detail">{c.detail}</span>
            <span class="spacer"></span>
            {#if c.count}<span class="count bad" title="Violations since the reset">{c.count}</span>{/if}
            {#if c.first_failed_at !== null}<span class="first mono" title="First failed">since {fmtAt(c.first_failed_at)}</span>{/if}
            {#if c.violations.length}<span class="caret">{open.has(c.name) ? '▾' : '▸'}</span>{/if}
          </button>
          {#if open.has(c.name) && c.violations.length}
            <ul class="violations mono">
              {#each [...c.violations].reverse() as v, i (i)}<li>{v}</li>{/each}
              {#if c.count > c.violations.length}<li class="more">… {c.count - c.violations.length} older not listed</li>{/if}
            </ul>
          {/if}
        </div>
      {/each}
    </div>
  {/if}
</section>

<section class="sec">
  <div class="sec-hdr"><span class="label">Event log</span></div>
  <SimEventLog />
</section>

<style>
  .sec { margin-bottom: var(--s5); }
  .sec-hdr { display: flex; align-items: center; flex-wrap: wrap; gap: var(--s2); margin-bottom: var(--s2); }
  .hint, .none { font-size: var(--fs-sm); color: var(--text-3); }
  .config { margin-bottom: var(--s2); display: flex; flex-direction: column; gap: var(--s1); }
  .cfg { width: 100%; min-height: 220px; resize: vertical; color: var(--text); white-space: pre; }

  .checks { background: var(--surface); border: 1px solid var(--border); border-radius: var(--r); }
  .check + .check { border-top: 1px solid var(--border); }
  .check.fail { background: var(--red-dim); }
  .head {
    width: 100%; display: flex; align-items: center; flex-wrap: wrap; gap: var(--s1) var(--s3);
    padding: var(--s2) var(--s3); background: none; border: none; color: inherit; text-align: left; cursor: pointer;
  }
  .head:disabled { cursor: default; }
  .chip { min-width: 40px; justify-content: center; }
  .name { font-size: var(--fs-md); font-weight: 600; }
  .detail { font-size: var(--fs-sm); color: var(--text-3); }
  .count.bad { color: var(--red); background: var(--red-dim); border-color: transparent; }
  .first { font-size: var(--fs-label); color: var(--text-3); }
  .caret { color: var(--text-3); width: 10px; }
  .violations { list-style: none; padding: 0 var(--s3) var(--s2) var(--s6); font-size: 11px; color: var(--text-2); display: flex; flex-direction: column; gap: 2px; }
  .violations li { overflow-wrap: anywhere; }
  .violations .more { color: var(--text-3); }
</style>
