// What can be done to a task, in one place. A task's page, a list row's "⋯" menu and a stack's task rows all ask here
// (`act`), and `TaskActions.svelte`, mounted once by the layout, carries it out: at once when the button said all
// there is to it, behind a short plan of what will happen when there is more (other tasks stop, a stack is
// detached) or when it cannot be taken back.

import { writable } from 'svelte/store'
import { editStackHref, editTaskHref } from './routes'
import { detaches } from './stacks'
import { isLive } from './status'
import type { StackState, Task } from './types'

/**
 * `restart` starts a stopped task again, with the params it had; `fresh` clears its logs and attempts first. On a
 * simulator, `kill` ends a running task without its shutdown and starts it again, `killdown` leaves it stopped.
 */
export type TaskActionKind = 'restart' | 'stop' | 'fresh' | 'delete' | 'kill' | 'killdown'

export type TaskRequest = {
  kind: TaskActionKind
  /** `process/id` */
  key: string
}

/** The action asked for, until the layout's TaskActions takes it. */
export const taskAction = writable<TaskRequest | null>(null)

/** Ask for an action on a task: `on:click={() => act('restart', t.key)}`. */
export function act(kind: TaskActionKind, key: string) {
  taskAction.set({ kind, key })
}

/** The action running on each task, by key: `aria-busy={$taskBusy[t.key] === 'restart'}` on the button that asks for it. */
export const taskBusy = writable<Record<string, TaskActionKind>>({})

/** An action the engine refused. */
export type TaskFailure = {
  kind: TaskActionKind
  message: string
  /** Tasks it requires that are not running and could not be started with it */
  missing: string[]
}

/** The last action that failed on each task, by key, until the next one on it: a task's page shows it under its name. */
export const taskFailed = writable<Record<string, TaskFailure>>({})

/** A refusal in one sentence, with what to start first when that is why. */
export function failureText(f: TaskFailure): string {
  return f.missing.length ? `${f.message} Start these first: ${f.missing.join(', ')}.` : f.message
}

/** Where a task's params are edited: in its stack's declaration, on its own column, when a stack declares it; else on its own form. */
export function editHref(key: string, stack: string | null): string {
  return stack ? editStackHref(stack, key) : editTaskHref(key)
}

/** One thing a write does: `stop quote/sol`, `detach sol-pair`. */
export type Step = {
  verb: 'stop' | 'start' | 'restart' | 'clear' | 'delete' | 'detach' | 'kill'
  /** What it is done to: a task's key, or for `detach` a stack's name */
  name: string
}

/** A write as its dialog shows it: the action, each thing it does, and whether it is shown first. */
export type Plan = {
  /** The dialog's title, before the task's name: "Stop", "Clear the logs of" */
  title: string
  /** The button that goes ahead: "Stop", "Clear" */
  verb: string
  steps: Step[]
  /** Something is stopped or deleted: focus starts on Cancel */
  danger: boolean
  /** Shown before it runs; false for one whose button said all there is to it */
  ask: boolean
  /** One line under the steps, for what no step says */
  note?: string
}

/** The live tasks that require `key`, directly or through another: the engine stops them with it, the furthest first. */
export function dependents(key: string, tasks: Pick<Task, 'key' | 'status' | 'targets'>[]): string[] {
  const out: string[] = []
  const visit = (k: string) => {
    for (const t of tasks) {
      if (!isLive(t.status) || t.key === key || out.includes(t.key) || !t.targets?.some(x => x.key === k)) continue
      visit(t.key)
      out.push(t.key)
    }
  }
  visit(key)
  return out
}

/**
 * What an action on task `t` does, step by step. Stopping it stops the tasks that require it first, restarting it
 * restarts them after it, and a stack that loses a task by hand (or gains one while paused) is detached. It is shown first (`ask`) when it has more than one
 * step, and always for clearing logs, deleting and killing, which cannot be taken back. A kill is a stop (or a restart)
 * that skips the task's shutdown: the same steps, and a line that says so.
 * `tasks` is every task, `stackOf` gives the stack that declares a key.
 */
export function plan(
  kind: TaskActionKind, t: Pick<Task, 'key' | 'status'>, tasks: Pick<Task, 'key' | 'status' | 'targets'>[],
  stackOf: (key: string) => StackState | null,
): Plan {
  const live = isLive(t.status)
  const needing = live ? dependents(t.key, tasks) : []
  const again = kind === 'restart' || kind === 'kill'
  const stops = live && !again ? [...needing, t.key] : []
  const steps: Step[] = stops.map(name => ({ verb: kind === 'killdown' && name === t.key ? 'kill' : 'stop', name }))
  if (kind === 'kill') steps.push({ verb: 'kill', name: t.key })
  if (kind === 'fresh') steps.push({ verb: 'clear', name: t.key })
  if (kind === 'delete') steps.push({ verb: 'delete', name: t.key })
  if (again || kind === 'fresh') steps.push({ verb: live && kind === 'restart' ? 'restart' : 'start', name: t.key })
  // The tasks that require it restart with it.
  if (again) for (const name of [...needing].reverse()) steps.push({ verb: 'restart', name })
  // A stop detaches the stack of each task it stops; a start by hand detaches a paused one.
  const loose = new Set<string>()
  for (const key of stops) {
    const s = stackOf(key)
    if (s && detaches(s, 'stop')) loose.add(s.spec.name)
  }
  const own = stackOf(t.key)
  if (own && (kind === 'restart' || kind === 'fresh') && detaches(own, 'start')) loose.add(own.spec.name)
  for (const name of loose) steps.push({ verb: 'detach', name })

  const killing = kind === 'kill' || kind === 'killdown'
  const verb = { stop: 'Stop', restart: live ? 'Restart' : 'Start', fresh: 'Clear', delete: 'Delete', kill: 'Kill and restart', killdown: 'Kill' }[kind]
  return {
    title: kind === 'fresh' ? 'Clear the logs of' : killing ? 'Kill' : verb, verb, steps,
    danger: kind !== 'restart', ask: steps.length > 1 || kind === 'fresh' || kind === 'delete' || killing,
    ...(killing ? { note: 'Its shutdown is skipped.' } : {}),
  }
}
