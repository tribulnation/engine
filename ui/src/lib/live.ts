// The stores every page reads for the shared derivations (see derive.ts).

import { derived, readable } from 'svelte/store'
import { history } from './activity'
import { controlFeed, feedStatus, health, histTasks, liveTasks, loaded, processes, stacks, stacksLoaded, taskStack } from './stores'
import { connection, failing, stopWords, taskStatus } from './derive'
import type { Wording } from './derive'
import { alarm } from './stacks'
import type { Task } from './types'

/** Every task the dashboard lists, live ones first: one row per key. */
export const tasks = derived([liveTasks, histTasks], ([$live, $hist]) => [...$live, ...$hist])

/** Each process by its name: a task's restart policy, its params and its States come from there. */
export const procs = derived(processes, $processes => new Map($processes.map(p => [p.name, p])))

/** The time, every 10 s: what relative times ("2 min ago") re-render on. */
export const now = readable(Date.now(), set => {
  // It stood still while nothing read it.
  set(Date.now())
  const timer = setInterval(() => set(Date.now()), 10_000)
  return () => clearInterval(timer)
})

/** The keys of the live tasks that keep failing now (`failing`): they stand with the failed ones wherever tasks are listed. */
export const failingKeys = derived([liveTasks, procs, now], ([$live, $procs, $now]) =>
  new Set($live.filter(t => failing(t, $procs.get(t.process), $now)).map(t => t.key)))

/** Whether a list holds something broken: a task that failed or keeps failing, a stack that is not as declared. The nav marks the other list with it. */
export const trouble = derived([tasks, stacks, failingKeys], ([$tasks, $stacks, $failing]) => ({
  tasks: $failing.size > 0 || $tasks.some(t => t.status === 'error'),
  stacks: $stacks.some(alarm),
}))

/**
 * How a task's status reads, the same on every page: `$statusOf(task)`. It knows the task's stack and who stopped
 * it (the stored history and the live feed), so a stopped task says "Stopped by cli", "Paused with its stack" or
 * "Ended on its own" wherever it is named.
 */
export const statusOf = derived([stacks, taskStack, history, controlFeed], ([$stacks, $taskStack, $history, $feed]) => {
  const byName = new Map($stacks.map(s => [s.spec.name, s]))
  return (t: Task): Wording => {
    const stack = byName.get($taskStack[t.key]) ?? null
    return taskStatus(t, stack, t.status === 'stopped' ? stopWords(t, stack, $history.entries, $feed) : null)
  }
})

/**
 * The first data is in: the tasks and, a moment later on the same feed, the stacks. A page worded or grouped by both
 * waits for this, so that it lands whole instead of re-laying itself a frame later. An engine without stacks is waited
 * for no longer than 300 ms.
 */
export const settled = readable(false, set => {
  let timer: ReturnType<typeof setTimeout> | undefined
  const stop = derived([loaded, stacksLoaded], both => both).subscribe(([tasksIn, stacksIn]) => {
    if (tasksIn && stacksIn) set(true)
    else if (tasksIn && !timer) timer = setTimeout(() => set(true), 300)
  })
  return () => {
    stop()
    clearTimeout(timer)
  }
})

export const conn = derived([health, feedStatus, loaded], ([$health, $feed, $loaded]) => connection($health.status, $feed, $loaded))

/** The page lost the engine: what it shows is from before, and nothing can be sent. Buttons that write are off while it holds. */
export const offline = derived(conn, $conn => $conn === 'offline')

/** What an engine that answers with errors said last; empty while it answers well, or not at all. */
export const engineSaid = derived(health, $health => $health.status === 'offline' ? $health.fault ?? '' : '')
