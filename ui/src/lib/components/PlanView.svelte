<!--
  An engine stack plan: the errors that block it and the warnings, then the steps in the order
  they run, then what stays as it is. With `result`, each step says how it went.
-->
<script lang="ts">
  import type { ApplyResult, Finding, Plan, PlanStep, StepOutcome } from '$lib/types'
  import { stepGroups } from '$lib/stacks'
  import { fmtValue, issuesByPath } from '$lib/utils'

  export let plan: Plan
  export let result: ApplyResult | null = null
  /** The plan shown before this one (a confirm answered with a new plan): steps that differ get marked */
  export let previous: Plan | null = null

  const ACTION: Record<PlanStep['action'], [string, string]> = {
    create: ['Start', 'c-green'],
    restart: ['Restart', 'c-blue'],
    stop: ['Stop', 'c-orange'],
    unchanged: ['Keep', ''],
  }

  $: issues = [...plan.errors.map(f => ({ f, error: true })), ...plan.warnings.map(f => ({ f, error: false }))]
  $: groups = stepGroups(plan)
  $: unchanged = plan.steps.filter(s => s.action === 'unchanged')
  $: seen = new Set((previous?.steps ?? []).map(stepSig))
  function stepSig(s: PlanStep): string {
    return `${s.action} ${s.key} ${JSON.stringify(s.diff)}`
  }
  $: outcomes = new Map((result?.steps ?? []).map(o => [o.key, o]))

  /** Field errors of an invalid-params finding, a task's or a class stack's. */
  function fieldErrors(f: Finding): string[] {
    const errors = f.data.errors
    if ((f.id !== 'engine.invalid-params' && f.id !== 'engine.invalid-stack-params') || !Array.isArray(errors)) return []
    return Object.entries(issuesByPath(errors)).map(([path, msg]) => `${path}: ${msg}`)
  }

  function outcomeOf(key: string): StepOutcome | undefined {
    return outcomes.get(key)
  }
</script>

<div class="plan">
  {#if issues.length}
    <section class="issues" aria-label="Errors and warnings">
      {#each issues as { f, error }, i (`${f.id}-${i}`)}
        <div class="finding {error ? 'f-block' : 'f-warn'}">
          <div class="f-head">
            <span class="f-sev">{error ? 'Blocks' : 'Warning'}</span>
            <span class="f-msg">{f.message}</span>
          </div>
          {#each fieldErrors(f) as e (e)}<div class="f-err mono">{e}</div>{/each}
          <div class="f-src mono">{f.id}</div>
        </div>
      {/each}
    </section>
  {/if}

  {#each groups as g (g.title)}
    <section class="group">
      <div class="label">{g.title}</div>
      <ul class="steps">
        {#each g.steps as s (s.key)}
          {@const out = outcomeOf(s.key)}
          <li class="step">
            <div class="s-head">
              <span class="chip {ACTION[s.action][1]}">{ACTION[s.action][0]}</span>
              <span class="s-key mono">{s.key}</span>
              {#if previous && !seen.has(stepSig(s))}<span class="chip c-yellow" title="Not in the plan you reviewed before">new in this plan</span>{/if}
              {#if out}
                <span class="outcome o-{out.outcome}">{out.outcome === 'done' ? 'Done' : out.outcome === 'failed' ? 'Failed' : 'Skipped'}</span>
              {/if}
            </div>
            {#if Object.keys(s.diff).length}
              <dl class="diff">
                {#each Object.entries(s.diff) as [field, d] (field)}
                  <dt class="mono">{field}</dt>
                  <dd class="mono"><span class="before">{fmtValue(d.before)}</span><span class="arrow" aria-label="becomes">→</span><span class="after">{fmtValue(d.after)}</span></dd>
                {/each}
              </dl>
            {/if}
            {#if s.disrupts.length}
              <div class="s-note">{s.action === 'stop' ? 'Also stops' : 'Interrupts'} <span class="mono">{s.disrupts.join(', ')}</span>{s.action === 'stop' ? '' : ' while it restarts'}</div>
            {/if}
            {#if out?.error}<div class="s-err mono">{out.error}</div>{/if}
          </li>
        {/each}
      </ul>
    </section>
  {/each}

  {#if unchanged.length}
    <details class="unchanged">
      <summary>{unchanged.length} task{unchanged.length === 1 ? '' : 's'} already as declared{unchanged.some(s => s.adopt) ? ', some taken over as they run' : ''}</summary>
      <ul>
        {#each unchanged as s (s.key)}
          <li class="mono">{s.key}{#if s.adopt}<span class="adopt"> taken over</span>{/if}</li>
        {/each}
      </ul>
    </details>
  {/if}
</div>

<style>
  .plan { display: flex; flex-direction: column; gap: var(--s4); }

  .issues { display: flex; flex-direction: column; gap: var(--s2); }
  .finding {
    border-radius: var(--r); padding: var(--s2) var(--s3);
    border: 1px solid var(--border); border-left: 3px solid var(--f, var(--border-strong));
    background: var(--f-dim, transparent);
    display: flex; flex-direction: column; gap: 4px;
  }
  .f-block { --f: var(--red); --f-dim: var(--red-dim); }
  .f-warn { --f: var(--yellow); --f-dim: var(--yellow-dim); }
  .f-head { display: flex; gap: var(--s2); align-items: baseline; flex-wrap: wrap; font-size: var(--fs-md); }
  .f-sev { font-size: var(--fs-label); font-weight: 700; text-transform: uppercase; letter-spacing: .5px; color: var(--f); flex-shrink: 0; }
  .f-msg { color: var(--text); overflow-wrap: anywhere; }
  .f-src { font-size: var(--fs-label); color: var(--text-3); }
  .f-err { font-size: var(--fs-sm); color: var(--red); overflow-wrap: anywhere; }

  .group { display: flex; flex-direction: column; gap: var(--s1); }
  .steps { list-style: none; display: flex; flex-direction: column; }
  .step { padding: var(--s2) 0; border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 4px; }
  .step:last-child { border-bottom: none; }
  .s-head { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .s-head .chip { min-width: 58px; justify-content: center; }
  .s-key { font-size: var(--fs-md); font-weight: 500; overflow-wrap: anywhere; }
  .outcome { margin-left: auto; font-size: var(--fs-sm); font-weight: 600; }
  .o-done { color: var(--green); }
  .o-failed { color: var(--red); }
  .o-skipped { color: var(--text-3); }
  .diff { display: grid; grid-template-columns: max-content 1fr; gap: 2px var(--s3); margin-left: 66px; font-size: var(--fs-sm); }
  .diff dt { color: var(--text-3); }
  .diff dd { display: flex; gap: 6px; flex-wrap: wrap; align-items: baseline; font-variant-numeric: tabular-nums; }
  .before { color: var(--text-3); text-decoration: line-through; text-decoration-color: color-mix(in srgb, var(--text-3) 60%, transparent); }
  .arrow { color: var(--text-3); }
  .after { color: var(--text); font-weight: 600; }
  .s-note { margin-left: 66px; font-size: var(--fs-sm); color: var(--text-3); }
  .s-err { margin-left: 66px; font-size: var(--fs-sm); color: var(--red); overflow-wrap: anywhere; }

  .unchanged summary { cursor: pointer; font-size: var(--fs-sm); color: var(--text-3); }
  .unchanged ul { list-style: none; margin: var(--s2) 0 0 var(--s4); font-size: var(--fs-sm); color: var(--text-2); display: flex; flex-direction: column; gap: 2px; }
  .adopt { color: var(--text-3); font-family: inherit; }

  @media (max-width: 720px) {
    .diff, .s-note, .s-err { margin-left: 0; }
  }
</style>
