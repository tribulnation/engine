<script lang="ts" context="module">
  import { writable } from 'svelte/store'

  /** Folded by the user; kept while switching tasks. */
  const folded = writable(false)
</script>

<script lang="ts">
  // The selected live task's dashboard States, updated from the websocket.
  import { onMount } from 'svelte'
  import { processes, task, taskStates } from '$lib/stores'
  import type { StateValue } from '$lib/types'
  import { fmtTime, relTime } from '$lib/utils'

  type Kind = 'bool' | 'null' | 'num' | 'str' | 'json' | 'cut'

  const NUMERIC = /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$|^-?(NaN|Infinity)$/i
  /** Strings longer than this are shown left-aligned, cut, with an expand toggle. */
  const SHORT = 40

  // Tick every second so ages stay live.
  let tick = 0
  onMount(() => {
    const timer = setInterval(() => { tick++ }, 1000)
    return () => clearInterval(timer)
  })

  $: key = $task?.key ?? ''
  $: names = ($processes.find(p => p.name === $task?.process)?.states ?? [])
    .filter(s => s.ui)
    .map(s => s.name)
  $: values = $taskStates[key]?.values ?? {}

  function kind(v: StateValue): Kind {
    if (v.truncated) return 'cut'
    const x = v.value
    if (typeof x === 'boolean') return 'bool'
    if (x === null) return 'null'
    if (typeof x === 'number' || (typeof x === 'string' && NUMERIC.test(x))) return 'num'
    if (typeof x === 'string') return 'str'
    return 'json'
  }

  function compact(v: StateValue): string {
    return typeof v.value === 'string' ? v.value : JSON.stringify(v.value)
  }

  function full(v: StateValue): string {
    return typeof v.value === 'string' ? v.value : JSON.stringify(v.value, null, 2)
  }

  function expandable(v: StateValue): boolean {
    const k = kind(v)
    return k === 'json' || k === 'cut' || (k === 'str' && compact(v).length > SHORT)
  }

  // Highlight a value when it changes; switching tasks starts over without highlights.
  let seenKey = ''
  let seen: Record<string, string> = {}
  let flashes: Record<string, number> = {}
  let open: Record<string, boolean> = {}
  $: track(key, values)

  function track(k: string, vals: Record<string, StateValue>) {
    if (k !== seenKey) {
      seenKey = k
      seen = {}
      flashes = {}
      open = {}
    }
    for (const [name, v] of Object.entries(vals)) {
      const text = JSON.stringify(v.value)
      if (name in seen && seen[name] !== text) flashes[name] = (flashes[name] ?? 0) + 1
      seen[name] = text
    }
    flashes = flashes
  }

  function toggle(name: string) {
    open = { ...open, [name]: !open[name] }
  }
</script>

<section class="states" aria-label="State">
  <button class="hdr" aria-expanded={!$folded} on:click={() => folded.update(f => !f)}>
    <span class="label">State</span>
    <span class="count">{names.length}</span>
    <span class="spacer"></span>
    <span class="chev" class:folded={$folded} aria-hidden="true">▾</span>
  </button>

  {#if !$folded}
    <div class="rows">
      {#each names as name (name)}
        {@const v = values[name]}
        {@const k = v ? kind(v) : null}
        <div class="row">
          <div class="name mono" title={name}>{name}</div>
          <div class="val" class:left={k === 'json' || k === 'cut' || (v && k === 'str' && expandable(v))}>
            {#if v && expandable(v)}
              <button class="exp" aria-expanded={!!open[name]} title={open[name] ? 'Collapse' : 'Expand'} on:click={() => toggle(name)}>{open[name] ? '−' : '+'}</button>
            {/if}
            {#key flashes[name]}
              <span class="v" class:flash={(flashes[name] ?? 0) > 0}>
                {#if !v}
                  <span class="muted">—</span>
                {:else if k === 'bool'}
                  <span class="chip" class:c-green={v.value === true}>{v.value ? 'on' : 'off'}</span>
                {:else if k === 'null'}
                  <span class="mono muted">None</span>
                {:else if k === 'num'}
                  <span class="mono num">{v.value}</span>
                {:else}
                  <span class="mono text" class:t-object={k === 'json'} title={k === 'str' ? compact(v) : undefined}>{compact(v)}</span>
                {/if}
              </span>
            {/key}
            {#if v?.truncated}
              <span class="chip c-yellow" title="Over 2 KB of JSON: only a preview is sent">cut</span>
            {/if}
          </div>
          <div class="age mono" title={v ? `Set at ${fmtTime(v.updated_at)}` : 'No value yet'}>
            {v && tick >= 0 ? relTime(v.updated_at) : ''}
          </div>
          {#if v && open[name]}
            <pre class="pre full">{full(v)}</pre>
          {/if}
        </div>
      {/each}
    </div>
  {/if}
</section>

<style>
  .states {
    border-bottom: 1px solid var(--border); background: var(--surface);
    flex-shrink: 0; display: flex; flex-direction: column; min-height: 0;
  }
  .hdr {
    display: flex; align-items: center; gap: var(--s2);
    padding: var(--s2) var(--pad-x); background: none; border: none; cursor: pointer;
    color: var(--text-3); text-align: left;
  }
  .hdr:hover .label, .hdr:hover .chev { color: var(--text-2); }
  .chev { font-size: var(--fs-sm); transition: transform .15s; }
  .chev.folded { transform: rotate(-90deg); }

  .rows {
    max-height: min(34vh, 280px); overflow-y: auto;
    padding: 0 var(--pad-x) var(--s2);
  }
  .row {
    display: grid; grid-template-columns: minmax(96px, 30%) minmax(0, 1fr) 64px;
    align-items: center; column-gap: var(--s3);
    min-height: 28px; border-top: 1px solid var(--border);
  }
  .name {
    font-size: var(--fs-sm); color: var(--text-2);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .val {
    display: flex; align-items: center; justify-content: flex-end; gap: var(--s2);
    min-width: 0; font-size: var(--fs-sm);
  }
  .val.left { justify-content: flex-start; }
  .v {
    display: inline-flex; min-width: 0; max-width: 100%;
    padding: 1px 5px; margin: 0 -5px; border-radius: var(--r-sm);
  }
  .num { color: var(--text); font-variant-numeric: tabular-nums; white-space: nowrap; }
  .text {
    color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .exp {
    flex-shrink: 0; width: 18px; height: 18px; line-height: 1;
    display: inline-flex; align-items: center; justify-content: center;
    background: var(--surface-2); color: var(--text-2);
    border: 1px solid var(--border); border-radius: var(--r-sm);
    font-family: var(--mono); font-size: var(--fs-sm); cursor: pointer;
  }
  .exp:hover { color: var(--text); border-color: var(--border-strong); }
  .age {
    font-size: var(--fs-label); color: var(--text-3); text-align: right; white-space: nowrap;
  }
  .full {
    grid-column: 1 / -1; margin: 0 0 var(--s2);
    max-height: 220px; white-space: pre-wrap; word-break: break-word;
  }

  .flash { animation: flash .9s ease-out; }
  @keyframes flash {
    from { background: color-mix(in srgb, var(--accent) 22%, transparent); }
    to   { background: transparent; }
  }
  @media (prefers-reduced-motion: reduce) { .flash { animation: none; } }

  @media (max-width: 720px) {
    .row { grid-template-columns: minmax(72px, 34%) minmax(0, 1fr) 52px; column-gap: var(--s2); }
  }
</style>
