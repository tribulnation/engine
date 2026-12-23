<!--
  A stack write that has nothing to type, as one short dialog: resume or apply again (the stored stack), pause (stop
  every task of it), remove, or release. Each asks the engine for a plan first and lists it, a line per task;
  confirming sends the plan's token, so the engine applies exactly what was shown or answers with the new plan, which
  then shows with what changed. An apply that fails part way stays open with how each step went. What went through
  is said in a toast, on whichever page.
  Editing and creating a stack are pages of their own (`StackForm`).
-->
<script lang="ts">
  import { getContext, onMount } from 'svelte'
  import { get } from 'svelte/store'
  import { selectedStack, stacks, stackWrite, selectStack } from '$lib/stores'
  import type { StackWriteMode } from '$lib/stores'
  import * as api from '$lib/api'
  import { ApiError, describeError } from '$lib/api'
  import type { ApplyResult, Plan, PlanResponse, PlanStep } from '$lib/types'
  import { actions, blocked, doneSentence, planChanges } from '$lib/stacks'
  import { lastWrite } from '$lib/pages/stacks/result'
  import Confirm from '$lib/ui/Confirm.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import { toast } from '$lib/ui/toast'
  import PlanView from './PlanView.svelte'

  /** The write asked for */
  export let mode: StackWriteMode
  /** The stack written */
  export let name: string

  /** Asks the manager for everything again; the layout provides it (a test mounts the dialog without one) */
  const refresh = getContext<(() => Promise<void>) | undefined>('refresh')

  /** The stack as it was when the dialog opened */
  const stack = get(stacks).find(s => s.spec.name === name) ?? null
  /** A resume of a pause (rather than applying again after drift, a failure or a takeover) */
  const resuming = stack?.status === 'paused'

  let plan: Plan | null = null
  let result: ApplyResult | null = null
  let planning = false
  let applying = false
  let error = ''
  /** Why the shown plan replaced the one confirmed (409) */
  let notice = ''
  /** The plan a 409 replaced, to mark what is new */
  let previous: Plan | null = null
  /** Steps of the reviewed plan that the new one no longer has */
  let dropped: PlanStep[] = []

  $: failed = !!result && !result.ok
  $: stuck = !plan || (!failed && blocked(plan))

  /** The dialog's title, the button that goes ahead, and what was done as it is said afterwards. */
  const WORDS: Record<StackWriteMode, [string, string, string]> = {
    resume: resuming ? [`Resume ${name}`, 'Resume', 'Resumed'] : [`Apply ${name} again`, 'Apply', 'Applied again'],
    pause: [`Pause ${name}`, 'Pause', 'Paused'],
    remove: [`Remove ${name}`, 'Remove', 'Removed'],
    release: [`Release ${name}`, 'Release', 'Released'],
  }
  const [title, verb, did] = WORDS[mode]
  /** What a release leaves behind: the tasks as they are, which is stopped for a paused stack */
  const RELEASED = `Its tasks ${resuming ? 'stay stopped' : 'keep running'}, unmanaged.`

  function call(confirm?: string): Promise<PlanResponse> {
    switch (mode) {
      case 'resume': return api.resumeStack(name, confirm)
      case 'pause': return api.pauseStack(name, confirm)
      case 'remove':
      case 'release': return api.deleteStack(name, { release: mode === 'release', confirm })
    }
  }

  /** Ask the engine for the plan; nothing changes. */
  async function review() {
    error = ''
    planning = true
    try {
      plan = (await call()).plan
      result = null
      notice = ''
      previous = null
      dropped = []
    } catch (e) {
      error = `The engine gave no plan: ${describeError(e)}`
    } finally {
      planning = false
    }
  }

  async function confirm() {
    if (!plan || failed) return void review()
    if (planning || applying || stuck) return
    error = ''
    applying = true
    try {
      const r = await call(plan.token)
      result = r.result ?? null
      plan = r.plan
      notice = ''
      previous = null
      dropped = []
      if (result && !result.ok) void refresh?.()
      else done(r)
    } catch (e) {
      const rejected = e instanceof ApiError ? e.plan : null
      if (rejected) {
        previous = plan
        plan = rejected.plan
        dropped = planChanges(previous, plan).dropped
        notice = rejected.reason === 'changed' ? 'The plan changed since you read it. Nothing was applied.' : 'An error blocks the plan now. Nothing was applied.'
      } else {
        error = `Could not confirm: ${describeError(e).replace(/\.$/, '')}. Check the stack before trying again.`
      }
    } finally {
      applying = false
    }
  }

  const VERB: Record<PlanStep['action'], string> = { stop: 'stop', restart: 'restart', create: 'start', unchanged: 'keep' }

  /** The write went through: say so where the operator looks, and go where its result is. */
  function done(r: PlanResponse) {
    const detail = mode === 'release' ? RELEASED : r.result ? doneSentence(r.result) : ''
    const gone = mode === 'remove' || mode === 'release'
    const here = get(selectedStack) === name
    // The page shows the stack as it is now: the toast says what was done, and leaves by itself.
    lastWrite.set(null)
    toast(`${did === 'Applied again' ? `Applied ${name} again` : `${did} ${name}`}. ${detail}`.trim())
    stackWrite.set(null)
    void refresh?.()
    if (gone && here) selectStack(null)
  }

  function close() {
    // An apply keeps going on the engine; closing only hides it, so don't close mid-way.
    if (!applying) stackWrite.set(null)
  }

  onMount(review)
</script>

<!-- Going ahead with a plan that was not read must take more than Enter: the focus starts on the way out. -->
<Confirm
  {title} verb={failed ? 'Plan again' : !plan && error ? 'Ask again' : verb} keep={failed ? 'Close' : 'Cancel'} danger
  busy={applying || (planning && (failed || !!error))} off={!failed && !(!plan && error) && stuck} {error}
  on:confirm={confirm} on:cancel={close}
>
  {#if plan}
    {#if notice}
      <p class="say" role="alert">{notice}{#if dropped.length}{' '}No longer in it: {dropped.map(s => `${VERB[s.action]} ${s.key}`).join(', ')}.{/if}</p>
    {/if}
    {#if failed && result}<p class="say bad" role="alert">It stopped part way: {result.reason ?? 'a step failed'}. The stack is marked failed.</p>{/if}
    <!-- A release stops nothing: its plan is one line. -->
    {#if mode === 'release' && !failed && !actions(plan).length && !plan.errors.length && !plan.warnings.length}
      <p class="say quiet alone">{RELEASED}</p>
    {:else}
      <PlanView {plan} {result} {previous} />
      {#if mode === 'release' && !failed}<p class="say quiet">{RELEASED}</p>{/if}
    {/if}
  {:else if !error}
    <Skeleton rows={Math.max(1, Math.min(stack?.spec.tasks.length ?? 2, 6))} label="Asking the engine for a plan" />
  {/if}
</Confirm>

<style>
  .say { padding: 0 0 10px; font-size: 12.5px; line-height: 18px; color: var(--yellow-text); overflow-wrap: anywhere; }
  .say.bad { color: var(--red-text); }
  .say.quiet { padding: 10px 0 0; color: var(--muted); }
  .say.alone { padding: 0; font-size: 13px; }
</style>
