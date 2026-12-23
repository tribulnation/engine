<!-- Carries out what `act` (lib/taskActions.ts) asks for, for every page: mounted once by the layout. A write whose
     button said all there is to it runs at once (a stop can be taken back from its toast); one that does more, or
     cannot be taken back, shows its plan first: a kill too, which skips the task's shutdown. A stack that the write
     detaches is said in plain words. A task with a write under way takes no second one. A refusal shows in the plan,
     or as a toast when there was none, and stays in `taskFailed` for the task's page. -->
<script lang="ts">
  import { get } from 'svelte/store'
  import { goto } from '$app/navigation'
  import * as api from '$lib/api'
  import { ApiError, describeError } from '$lib/api'
  import { tasks } from '$lib/live'
  import { PAGES } from '$lib/routes'
  import { DETACH_MEANS, detaches } from '$lib/stacks'
  import { isLive } from '$lib/status'
  import { attempts, histTasks, logs, selectedKey, stacks, task, taskStack } from '$lib/stores'
  import { failureText, plan, taskAction, taskBusy, taskFailed } from '$lib/taskActions'
  import type { Plan, TaskActionKind, TaskFailure, TaskRequest } from '$lib/taskActions'
  import type { StackState, Task } from '$lib/types'
  import Confirm from '$lib/ui/Confirm.svelte'
  import EntityName from '$lib/ui/EntityName.svelte'
  import { dismiss, toast } from '$lib/ui/toast'

  /** Asks the manager for everything again, after a write */
  export let refresh: () => Promise<void>

  let asking: { kind: TaskActionKind, task: Task, plan: Plan } | null = null
  let busy = false
  let error = ''

  $: if ($taskAction) take($taskAction)

  function stackOf(key: string): StackState | null {
    return get(stacks).find(s => s.spec.name === get(taskStack)[key]) ?? null
  }

  function take({ kind, key }: TaskRequest) {
    taskAction.set(null)
    // A second press while the first is on its way does nothing.
    if (asking || get(taskBusy)[key]) return
    const open = get(task)
    const t = get(tasks).find(x => x.key === key) ?? (open?.key === key ? open : null)
    if (!t) return
    const p = plan(kind, t, get(tasks), stackOf)
    if (!p.ask) return void now(kind, t)
    error = ''
    asking = { kind, task: t, plan: p }
  }

  function without<T>(record: Record<string, T>, key: string): Record<string, T> {
    const rest = { ...record }
    delete rest[key]
    return rest
  }

  /** The toast that offers to take a stop back, by task: it goes when something else is done to the task. */
  const undos: Record<string, number> = {}

  /** Do it, and ask the manager for the result. A refusal is kept in `taskFailed` and thrown on. */
  async function run(kind: TaskActionKind, t: Task) {
    const { process, id, key } = t
    if (undos[key]) dismiss(undos[key])
    delete undos[key]
    taskFailed.update(all => without(all, key))
    taskBusy.update(all => ({ ...all, [key]: kind }))
    try {
      if (kind === 'stop') await api.stopTask(process, id)
      else if (kind === 'kill' || kind === 'killdown') await api.killTask(process, id, kind === 'kill')
      else if (kind === 'restart') await api.restartTask(process, id, t.params)
      else if (kind === 'fresh') {
        await api.stopTask(process, id).catch(() => {})
        await api.clearTaskLogs(process, id)
        if (get(selectedKey) === key) {
          logs.set([])
          attempts.set([])
        }
        await api.restartTask(process, id, t.params)
      } else {
        await api.purgeTask(process, id)
        histTasks.update(all => all.filter(x => x.key !== key))
        toast(`Deleted ${key}`)
        if (get(selectedKey) === key) void goto(PAGES.tasks)
      }
      await refresh()
    } catch (e) {
      const failure: TaskFailure = { kind, message: describeError(e), missing: e instanceof ApiError ? e.missing : [] }
      taskFailed.update(all => ({ ...all, [key]: failure }))
      throw new Error(failureText(failure))
    } finally {
      taskBusy.update(all => without(all, key))
    }
  }

  /** Without a plan: the result shows on the task; a stop can be taken back from its toast. */
  async function now(kind: TaskActionKind, t: Task) {
    const stack = stackOf(t.key)
    const verb = kind === 'stop' ? 'stop' : isLive(t.status) ? 'restart' : 'start'
    try {
      await run(kind, t)
      // Starting it again under a paused stack would detach the stack: no quiet undo there.
      if (kind === 'stop') undos[t.key] = toast(`Stopped ${t.key}`, stack && detaches(stack, 'start') ? {} : { undo: () => run('restart', t) })
    } catch (e) {
      // The task's own page says it under the name.
      if (get(selectedKey) !== t.key) toast(`Could not ${verb} ${t.key}: ${describeError(e)}`, { tone: 'bad' })
    }
  }

  async function confirm() {
    if (!asking || busy) return
    busy = true
    error = ''
    const { key } = asking.task
    try {
      await run(asking.kind, asking.task)
      asking = null
    } catch (e) {
      error = describeError(e)
      // Said here, in the dialog: not a second time on the page behind it.
      taskFailed.update(all => without(all, key))
    } finally {
      busy = false
    }
  }
</script>

{#if asking}
  {@const p = asking.plan}
  <Confirm title="{p.title} {asking.task.key}" verb={p.verb} danger={p.danger} {busy} {error} on:confirm={confirm} on:cancel={() => { asking = null }}>
    <svelte:fragment slot="title">{p.title} <EntityName kind="task" name={asking.task.key} link={false} /></svelte:fragment>
    <ul class="plan">
      {#each p.steps as s (s.verb + s.name)}
        {#if s.verb === 'detach'}
          <li class="loose"><EntityName kind="stack" name={s.name} link={false} /> {DETACH_MEANS}</li>
        {:else}
          <li><span class="verb {s.verb}">{s.verb}</span><EntityName kind="task" name={s.name} link={false} /></li>
        {/if}
      {/each}
    </ul>
    {#if p.note}<p class="note">{p.note}</p>{/if}
  </Confirm>
{/if}

<style>
  .plan { list-style: none; border-top: 1px solid var(--border); }
  .plan li { display: grid; grid-template-columns: 64px minmax(0, 1fr); column-gap: 12px; align-items: baseline; padding: 8px 0; border-bottom: 1px solid var(--border-soft); }
  .verb { font-size: 12.5px; color: var(--muted); }
  .verb.start { color: var(--green-text); }
  .verb.stop, .verb.delete, .verb.clear, .verb.kill { color: var(--red-text); }
  .verb.restart { color: var(--yellow-text); }
  .plan li.loose { display: block; font-size: 12.5px; line-height: 1.5; color: var(--yellow-text); overflow-wrap: anywhere; }
  .note { margin-top: 10px; font-size: 12.5px; color: var(--muted); }
</style>
