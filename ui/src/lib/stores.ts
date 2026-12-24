import { derived, get, writable } from 'svelte/store'
import { goto } from '$app/navigation'
import type { Attempt, ControlAction, Health, LogEntry, Process, StackState, StateValue, Task, TaskStates } from './types'
import { HISTORY_LIMIT, CONTROL_FEED_LIMIT } from './config'
import { isLive } from './status'
import { ALL_LOGS } from './logs'
import { stackOfTask } from './stacks'
import type { LogScope } from './logs'
import { PAGES, stackHref } from './routes'

// ── core data ────────────────────────────────────────────────────────────────

export const health = writable<Health>({ status: 'unknown' })
export const liveTasks = writable<Task[]>([])
export const histTasks = writable<Task[]>([])
export const processes = writable<Process[]>([])
/** Whether the first snapshot (or poll) has arrived. */
export const loaded = writable<boolean>(false)
/** The task whose page is open, as `process/id`. */
export const selectedKey = writable<string | null>(null)
export const task = writable<Task | null>(null)
export const logs = writable<LogEntry[]>([])
export const attempts = writable<Attempt[]>([])
export const lastRefresh = writable<string>('—')
/** Control actions seen on the websocket since the page loaded, newest first. */
export const controlFeed = writable<ControlAction[]>([])
/** Live tasks' dashboard States, by task key: the latest attempt's values only. */
export const taskStates = writable<Record<string, TaskStates>>({})

function newer(a: StateValue, b: StateValue | undefined): boolean {
  return !b || Date.parse(a.updated_at) >= Date.parse(b.updated_at)
}

/** Merge State values of a task's attempt: a later attempt replaces the earlier one's,
 * an earlier one is ignored, and within an attempt the latest `updated_at` wins. */
export function mergeStates(key: string, start: number, attempt: number, values: Record<string, StateValue>) {
  taskStates.update(all => {
    const cur = all[key]
    const order = cur ? start - cur.start || attempt - cur.attempt : 1
    if (order < 0) return all
    const base: Record<string, StateValue> = !cur || order > 0 ? {} : cur.values
    const merged = { ...base }
    for (const [name, v] of Object.entries(values)) if (newer(v, base[name])) merged[name] = v
    return { ...all, [key]: { start, attempt, values: merged } }
  })
}

/** Seed States from a task fetched over HTTP, if it has them. */
export function seedStates(t: Task) {
  if (t.states) mergeStates(t.key, t.start, t.attempt, t.states)
}

/** Replace the task lists; history leaves out live tasks. */
export function setTasks(live: Task[], history?: Task[]) {
  liveTasks.set(live)
  const liveKeys = new Set(live.map(t => t.key))
  taskStates.update(all => Object.fromEntries(Object.entries(all).filter(([k]) => liveKeys.has(k))))
  live.forEach(seedStates)
  if (history) {
    histTasks.set(history.filter(t => !liveKeys.has(t.key)).slice(0, HISTORY_LIMIT))
  }
  const sel = get(selectedKey)
  if (sel) {
    const found = live.find(t => t.key === sel) ?? history?.find(t => t.key === sel)
    if (found) task.set(found)
  }
  loaded.set(true)
}

/** Apply a task snapshot from the feed: live ones go to the live list, finished ones to history. */
export function upsertTask(t: Task) {
  if (isLive(t.status)) {
    histTasks.update(hs => hs.filter(h => h.key !== t.key))
    liveTasks.update(ts => {
      const i = ts.findIndex(x => x.key === t.key)
      if (i < 0) return [...ts, t]
      const next = [...ts]
      next[i] = t
      return next
    })
  } else {
    liveTasks.update(ts => ts.filter(x => x.key !== t.key))
    taskStates.update(({ [t.key]: _, ...rest }) => rest)
    histTasks.update(hs => {
      const prev = hs.find(h => h.key === t.key)
      const row = { ...t, log_count: t.log_count ?? prev?.log_count }
      return [row, ...hs.filter(h => h.key !== t.key)].slice(0, HISTORY_LIMIT)
    })
  }
  if (get(selectedKey) === t.key) task.set(t)
}

export function pushControl(action: ControlAction) {
  controlFeed.update(feed => [action, ...feed].slice(0, CONTROL_FEED_LIMIT))
}

// ── stacks ───────────────────────────────────────────────────────────────────

/** Every stack, by name. */
export const stacks = writable<StackState[]>([])
/** Whether the stacks have arrived (feed or poll); the engine may predate stacks. */
export const stacksLoaded = writable<boolean>(false)
/** The stack whose page is open (`/stacks/<name>`), set by that page. */
export const selectedStack = writable<string | null>(null)
/** Which stack declares each task, by task key. */
export const taskStack = derived(stacks, $stacks => stackOfTask($stacks))

export function setStacks(all: StackState[]) {
  stacks.set([...all].sort((a, b) => a.spec.name.localeCompare(b.spec.name)))
  stacksLoaded.set(true)
}

export function upsertStack(s: StackState) {
  stacks.update(all => {
    const rest = all.filter(x => x.spec.name !== s.spec.name)
    return [...rest, s].sort((a, b) => a.spec.name.localeCompare(b.spec.name))
  })
}

export function removeStack(name: string) {
  stacks.update(all => all.filter(x => x.spec.name !== name))
}

/**
 * A stack write asked for: `resume` it (apply the stored spec again), `pause` it (stop every task of it), `remove`
 * it (stop its tasks) or `release` it (keep them running unmanaged), each in a dialog that shows the engine's plan
 * before confirming. Editing and declaring a stack are pages (the stack form).
 */
export type StackWriteMode = 'resume' | 'remove' | 'release' | 'pause'

export type StackWriteRequest = {
  mode: StackWriteMode
  name: string
}

export const stackWrite = writable<StackWriteRequest | null>(null)

/** Go to a stack's page; null goes to the list. */
export function selectStack(name: string | null) {
  void goto(name ? stackHref(name) : PAGES.stacks)
}

// ── view state ───────────────────────────────────────────────────────────────

/** Showing the fixture of `?mock=1` instead of a manager. */
export const mock = writable<boolean>(false)

/** Which start or attempt the logs view shows. */
export const logScope = writable<LogScope>(ALL_LOGS)

// ── websocket feed status ────────────────────────────────────────────────────

export type FeedStatus = 'connecting' | 'connected' | 'reconnecting' | 'polling'

export const feedStatus = writable<FeedStatus>('connecting')

// ── actions ──────────────────────────────────────────────────────────────────

/**
 * The task whose page is open (`/tasks/<process>/<id>`), set by that page; null when it closes.
 * Its tab, log level and log scope come from the page's URL.
 */
export function openTask(key: string | null) {
  if (get(selectedKey) === key) return
  selectedKey.set(key)
  // Seed the detail from list data so it never flashes "loading" for a visible task.
  task.set(key ? get(liveTasks).find(t => t.key === key) ?? get(histTasks).find(t => t.key === key) ?? null : null)
  logs.set([])
  attempts.set([])
}
