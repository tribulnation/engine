<!--
  An engine stack plan as a short list, in the order it runs: what blocks it, then one line per task that stops,
  restarts or starts, and one line counting those that stay. A restart shows each param that changes under the name
  the form has for it, old to new; a stop or restart names the tasks it takes down with it. With `result` (a plan
  that was applied) each line says how it went. After a confirm the engine answered with another plan (`previous`),
  the lines that are new are marked. `said` leaves out the findings a form already shows on its cells.
-->
<script lang="ts">
  import type { ApplyResult, Finding, Plan, PlanStep, StepAction } from '$lib/types'
  import { actions, outcomes, planChanges } from '$lib/stacks'
  import { fmtIsoDuration, fmtValue, issuesByPath, pathWords } from '$lib/utils'
  import EntityName from '$lib/ui/EntityName.svelte'

  export let plan: Plan
  export let result: ApplyResult | null = null
  /** The plan shown before this one (a confirm answered with a new plan): steps that differ get marked */
  export let previous: Plan | null = null
  /** Findings shown elsewhere already */
  export let said: Finding[] = []

  const VERB: Record<StepAction, string> = { stop: 'stop', restart: 'restart', create: 'start', unchanged: 'keep' }

  $: findings = [...plan.errors.map(f => ({ f, error: true })), ...plan.warnings.map(f => ({ f, error: false }))].filter(x => !said.includes(x.f))
  // Stops run first, then the restarts and starts layer by layer.
  $: steps = [...actions(plan)].sort((a, b) => Number(a.action !== 'stop') - Number(b.action !== 'stop') || (a.action === 'stop' ? 0 : a.layer - b.layer))
  $: stays = plan.steps.length - steps.length
  $: added = previous ? planChanges(previous, plan).added : new Set<string>()
  $: went = outcomes(result)
  $: own = new Set(steps.map(s => s.key))

  /** A finding in one line: its message, then the field errors of invalid params. */
  function line(f: Finding): string {
    const errors = f.data.errors
    const fields = (f.id === 'engine.invalid-params' || f.id === 'engine.invalid-stack-params') && Array.isArray(errors)
      ? Object.entries(issuesByPath(errors)).map(([path, msg]) => `${path ? pathWords(path) : 'params'}: ${msg}`) : []
    return [f.message, ...fields].join('; ')
  }

  const shown = (v: unknown) => typeof v === 'string' ? fmtIsoDuration(v) : fmtValue(v)

  /** What a step does besides: the tasks it takes down that have no line of their own, or that it takes over a task that runs. */
  function note(s: PlanStep, own: Set<string>): string {
    const others = s.disrupts.filter(k => !own.has(k))
    if (others.length) return `${s.action === 'stop' ? 'also stops' : 'interrupts'} ${others.join(', ')}`
    return s.adopt ? 'runs already: taken over as it is' : ''
  }
</script>

<ul class="plan">
  {#each findings as { f, error }, i (`${f.id}-${i}`)}
    <li class="say" class:bad={error} role={error ? 'alert' : undefined}>{line(f)}</li>
  {/each}
  {#each steps as s (s.key)}
    {@const out = went.get(s.key)}
    <li class="step" data-step={s.action}>
      <span class="verb {s.action}">{VERB[s.action]}</span>
      <div class="what">
        <EntityName kind="task" name={s.key} link={false} />
        {#if added.has(s.key)}<span class="new">new</span>{/if}
        {#each Object.entries(s.action === 'restart' ? s.diff : {}) as [key, d] (key)}
          <p class="chg"><span>{key}</span> <s>{shown(d.before)}</s> <b>{shown(d.after)}</b></p>
        {/each}
        {#if note(s, own)}<p class="note">{note(s, own)}</p>{/if}
        {#if out?.error}<p class="note bad">{out.error}</p>{/if}
      </div>
      {#if out}<span class="end {out.outcome}">{out.outcome}</span>{/if}
    </li>
  {/each}
  {#if stays > 0 && steps.length}
    <li class="rest">{stays} unchanged</li>
  {:else if !steps.length && !plan.errors.length}
    <li class="rest">{plan.pause || plan.delete ? 'No task of it runs.' : 'Every task runs as declared.'}</li>
  {/if}
</ul>

<style>
  .plan { list-style: none; border-top: 1px solid var(--border); }
  .plan li { padding: 8px 0; border-bottom: 1px solid var(--border-soft); overflow-wrap: anywhere; }
  .step { display: grid; grid-template-columns: 64px minmax(0, 1fr) auto; column-gap: 12px; align-items: baseline; }
  .verb, .rest, .note, .end { font-size: 12.5px; color: var(--muted); }
  .verb.create { color: var(--green-text); }
  .verb.stop { color: var(--red-text); }
  .verb.restart { color: var(--yellow-text); }
  .what { min-width: 0; }
  .new { margin-left: 8px; font-size: 12px; color: var(--yellow-text); }
  .chg { font: 12.5px/18px var(--font-data); color: var(--muted); }
  .chg s { color: var(--muted-2); }
  .chg b { font-weight: 600; color: var(--text); }
  .say { font-size: 12.5px; line-height: 18px; color: var(--yellow-text); }
  .bad, .end.failed { color: var(--red-text); }
  .end.done { color: var(--green-text); }
</style>
