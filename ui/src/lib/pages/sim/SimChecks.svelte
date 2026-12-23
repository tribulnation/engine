<!-- Sim, Checks: the invariants the engine holds the run to. A failing one is open at the top and says what is wrong:
     for a check over groups of markets, each group that is off with its positions and net as they are now; for the
     others, each violation with the market or task it is about. Every name opens the place to look. What passes and
     what is not set up are one row each (`?show=`). -->
<script lang="ts">
  import * as api from '$lib/api'
  import { parseMarketId } from '$lib/markets'
  import { PAGES, taskHref, withQuery } from '$lib/routes'
  import { fmtAt, simChecks, simState } from '$lib/sim'
  import type { CheckData, ChecksConfigReq, ChecksData } from '$lib/sim'
  import Confirm from '$lib/ui/Confirm.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { toast } from '$lib/ui/toast'
  import { queryParam } from '$lib/url'
  import ChecksConfigDialog from './ChecksConfigDialog.svelte'
  import SimMarket from './SimMarket.svelte'
  import { CHECK_MEANS, GROUP_CHECKS, findings, groupNets, listed, signed, verdict } from './checks'

  /** Violations listed before the rest folds away */
  const FIRST = 5
  /** The folded rows that are open: `passing`, `off` */
  const show = queryParam('show', '', ['', 'passing', 'off'])

  let confirming = false
  let editing = false
  let busy = false
  let error = ''

  $: checks = $simChecks
  $: v = verdict(checks)
  $: markets = $simState?.markets ?? []
  $: ids = markets.map(m => m.id)
  $: nets = checks ? groupNets(checks.config, markets) : []
  $: counted = v.failing.reduce((n, c) => n + c.count, 0)
  /** The market each task tracks, to open the task's belief on Truth. */
  $: tracked = Object.fromEntries(($simState?.beliefs ?? []).map(b => [b.task, b.market]))

  const truthOf = (market: string) => withQuery(PAGES.sim, { tab: 'truth', market })

  /** A market inside its group: the account and exchange are what tells the legs apart. */
  function legName(market: string): string {
    const ref = parseMarketId(market)
    return ref ? [ref.account, ref.exchange].filter(Boolean).join(' ') : market
  }

  /** What a check runs over, where its meaning does not say: the groups, the limits, the tasks. */
  function over(c: CheckData, config: ChecksData['config']): string {
    if (GROUP_CHECKS.includes(c.name)) return `Over ${listed(Object.keys(config.groups))}.`
    return c.name === 'beliefs_track' || c.name === 'within_limits' ? `${c.detail}.` : ''
  }
  const fold = (id: 'passing' | 'off') => { $show = $show === id ? '' : id }

  async function reset(config?: ChecksConfigReq) {
    busy = true
    error = ''
    try {
      done(await api.resetChecks(config))
    } catch (e) {
      error = api.describeError(e)
    } finally {
      busy = false
    }
  }

  function done(got: ChecksData) {
    simChecks.set(got)
    confirming = false
    editing = false
    toast(`The checks count from ${fmtAt(got.since)} on`)
  }
</script>

{#if !checks}
  <Skeleton rows={5} label="Loading the checks" />
{:else}
  {#each v.failing as c (c.name)}
    {@const all = findings(c, checks.config, ids)}
    <section class="check" aria-label={c.label}>
      <header>
        <Mark kind="fail" label="failing" />
        <h2>{c.label}</h2>
        <p class="tally">
          {c.count} {c.count === 1 ? 'violation' : 'violations'}{#if c.first_failed_at !== null}<span class="first">{' · '}first at {fmtAt(c.first_failed_at)}</span>{/if}
        </p>
      </header>
      {#if GROUP_CHECKS.includes(c.name)}
        {#each nets as g (g.name)}
          {@const mine = all.filter(f => f.subject.name === g.name)}
          {#if mine.length || g.off}
            <div class="found">
              <span class="gname">{g.name}</span>
              <span class="legs">
                {#each g.legs as l (l.market)}
                  <a class="leg" href={truthOf(l.market)} title="Open {l.market} on Truth">{legName(l.market)} <span class="number">{signed(l.position)}</span>{#if l.multiplier !== '1'}<span class="number-unit">× {l.multiplier}</span>{/if}</a>
                {/each}
              </span>
              <span class="net">net <span class="number" class:off={g.off}>{signed(g.net)}</span> <span class="target">of {g.target} ± {g.tolerance}</span></span>
              <span class="said">{mine.length ? mine[0].text : 'off target now, not yet for too long'}</span>
              {#if mine.length > 1}
                <details>
                  <summary>{mine.length - 1} earlier</summary>
                  <ul>{#each mine.slice(1) as f, i (i)}<li>{f.text}</li>{/each}</ul>
                </details>
              {/if}
            </div>
          {/if}
        {/each}
      {:else}
        {#each all.slice(0, FIRST) as f, i (i)}
          <div class="found">
            {#if f.subject.kind === 'market'}<a class="gname" href={truthOf(f.subject.name)}><SimMarket id={f.subject.name} /></a>
            {:else if f.subject.kind === 'task'}<a class="gname" href={taskHref(f.subject.name)}>{f.subject.name}</a>
            {:else if f.subject.name}<span class="gname">{f.subject.name}</span>{/if}
            {#if f.subject.kind === 'task' && tracked[f.subject.name]}<a class="leg" href={truthOf(tracked[f.subject.name])}>Compare on Truth</a>{/if}
            <span class="said">{f.text}</span>
          </div>
        {/each}
        {#if all.length > FIRST}
          <details class="rest">
            <summary>{all.length - FIRST} earlier{c.count > all.length ? `, of ${c.count} in all` : ''}</summary>
            <ul>{#each all.slice(FIRST) as f, i (i)}<li>{f.subject.name}{f.subject.name ? ': ' : ''}{f.text}</li>{/each}</ul>
          </details>
        {/if}
      {/if}
      {#if c.count > c.violations.length}<p class="kept">The newest {c.violations.length} of {c.count} are kept.</p>{/if}
    </section>
  {/each}

  <List label="Checks" solo>
    {#if v.failing.length === 0 && v.passing.length === 0}
      <li><div class="row off"><Mark kind="busy" label="waiting" /><span class="name">No check has run yet</span></div></li>
    {/if}
    {#if v.passing.length}
      <li>
        <button type="button" class="row more" aria-expanded={$show === 'passing'} on:click={() => fold('passing')}>
          <svg class="caret" class:open={$show === 'passing'} viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>
          <span>{v.failing.length ? `${v.passing.length} passing` : v.passing.length === 1 ? 'The one check passes' : `All ${v.passing.length} checks pass`}</span>
        </button>
      </li>
      {#if $show === 'passing'}
        {#each v.passing as c (c.name)}
          <li><div class="row"><Mark kind="run" label="passing" /><span class="name">{c.label}</span><span class="why means">{CHECK_MEANS[c.name]} {over(c, checks.config)}</span></div></li>
        {/each}
      {/if}
    {/if}
    {#if v.off.length}
      <li>
        <button type="button" class="row more" aria-expanded={$show === 'off'} on:click={() => fold('off')}>
          <svg class="caret" class:open={$show === 'off'} viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg>
          <span>{v.off.length} not set up</span>
        </button>
      </li>
      {#if $show === 'off'}
        {#each v.off as c (c.name)}
          <li><div class="row off"><Mark kind="stop" label="not set up" /><span class="name">{c.label}</span><span class="why means">{CHECK_MEANS[c.name]} The config has {GROUP_CHECKS.includes(c.name) ? 'no groups' : 'no limits'} for it.</span></div></li>
        {/each}
      {/if}
    {/if}
  </List>

  <div class="tools">
    <button class="btn" on:click={() => { editing = true }}>Edit config</button>
    <button class="btn" aria-busy={busy && !confirming} on:click={() => counted ? (confirming = true) : reset()}>Reset checks</button>
    <span class="since">since {checks.since ? fmtAt(checks.since) : 'the start'} · every {checks.config.interval} s</span>
  </div>
  {#if error && !confirming}<p class="failed" role="alert">Could not reset the checks: {error}</p>{/if}
{/if}

{#if confirming && checks}
  <!-- As every other confirm: the action in the title, one line on what goes, Cancel and one verb. -->
  <Confirm title="Reset the checks" verb="Reset" danger {busy} {error} on:confirm={() => reset()} on:cancel={() => { confirming = false; error = '' }}>
    Forgets the {counted} {counted === 1 ? 'violation' : 'violations'} counted since {checks.since ? fmtAt(checks.since) : 'the simulator started'}.
  </Confirm>
{/if}
{#if editing && checks}
  <ChecksConfigDialog config={checks.config} violations={counted} on:close={() => { editing = false }} on:applied={e => done(e.detail)} />
{/if}

<style>
  /* A failing check: its name as a line of the page, then what is off, one block each. */
  .check { border-top: 1px solid var(--border); padding: 12px 8px 14px; }
  .check header { display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; column-gap: 12px; align-items: baseline; }
  .check header :global(.mark) { align-self: center; }
  h2 { font-family: var(--font-data); font-size: 13px; font-weight: 600; line-height: 22px; }
  .tally { font-size: 12.5px; color: var(--red-text); }
  .first { color: var(--muted); }
  .found { display: grid; grid-template-columns: 72px minmax(0, 1fr) auto; gap: 2px 12px; align-items: baseline; margin: 10px 0 0 28px; font-size: 12.5px; }
  .gname { font-family: var(--font-data); font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
  a.gname:hover { color: var(--accent-text); }
  .legs { display: flex; flex-wrap: wrap; gap: 2px 16px; }
  .leg { color: var(--text-soft); text-decoration: underline; text-decoration-color: var(--border-2); text-underline-offset: 4px; white-space: nowrap; }
  .leg:hover { color: var(--accent-text); text-decoration-color: currentColor; }
  .net { color: var(--muted); white-space: nowrap; text-align: right; }
  .target { color: var(--muted-2); }
  .off { color: var(--red-text); font-weight: 600; }
  .said { grid-column: 2 / -1; font-family: var(--font-data); font-size: 12px; line-height: 1.5; color: var(--red-text); overflow-wrap: anywhere; }
  details { grid-column: 2 / -1; font-size: 12px; color: var(--muted); }
  details.rest { margin: 8px 0 0 28px; }
  summary { cursor: pointer; width: fit-content; min-height: 22px; }
  summary:hover { color: var(--text); }
  details ul { list-style: none; margin-top: 4px; display: grid; gap: 3px; font-family: var(--font-data); overflow-wrap: anywhere; }
  .kept { margin: 8px 0 0 28px; font-size: 12px; color: var(--muted-2); }

  .row .means { font-family: var(--font-body); font-size: 12.5px; color: var(--muted); }
  .caret { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  .caret.open { transform: rotate(90deg); }

  .tools { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 20px; }
  .since { margin-left: 4px; font-size: 12px; color: var(--muted-2); }
  .failed { margin-top: 8px; font-size: 12.5px; color: var(--red-text); overflow-wrap: anywhere; }
  @media (max-width: 768px) {
    .check { padding: 14px 4px; }
    .check header { grid-template-columns: 16px minmax(0, 1fr); column-gap: 10px; }
    .tally { grid-column: 2; }
    .found { grid-template-columns: minmax(0, 1fr) auto; margin-left: 26px; }
    .legs, .said, details { grid-column: 1 / -1; }
    .net { grid-row: 1; grid-column: 2; }
    .leg { min-height: 40px; display: inline-flex; align-items: center; gap: 6px; }
    summary { padding: 10px 0; min-height: 40px; }
    details.rest, .kept { margin-left: 26px; }
  }
</style>
