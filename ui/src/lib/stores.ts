import { derived, get, writable } from 'svelte/store'
import type { Attempt, ControlAction, Health, LogEntry, Process, StackState, StateValue, Task, TaskStates } from './types'
import { HISTORY_LIMIT, CONTROL_FEED_LIMIT } from './config'
import { isLive } from './status'
import { ALL_LOGS } from './logs'
import { stackOfTask } from './stacks'
import type { LogScope } from './logs'

// ── core data ────────────────────────────────────────────────────────────────

export const health = writable<Health>({ status: 'unknown' })
export const liveTasks = writable<Task[]>([])
export const histTasks = writable<Task[]>([])
export const processes = writable<Process[]>([])
/** Whether the first snapshot (or poll) has arrived. */
export const loaded = writable<boolean>(false)
export const selectedKey = writable<string | null>(null)
export const task = writable<Task | null>(null)
export const logs = writable<LogEntry[]>([])
export const olderLogsAvailable = writable<boolean>(false)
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
 * A stack write in progress: `edit` (or `create`) its tasks, `resume` it (apply the stored
 * spec again), `pause` it (stop every task of it), `remove` it (stop its tasks)
 * or `release` it (keep them running unmanaged). Each shows the engine's plan before confirming.
 */
export type StackWriteMode = 'create' | 'edit' | 'resume' | 'remove' | 'release' | 'pause'

export type StackWriteRequest = {
  mode: StackWriteMode
  name: string | null
  /** A task key to open in the editor (from Modify params… on a stack's task) */
  focus?: string
}

export const stackWrite = writable<StackWriteRequest | null>(null)

/** Open a stack on the Stacks page; null shows the list. */
export function selectStack(name: string | null) {
  selectedStack.set(name)
  view.set('stacks')
}

// ── task search ──────────────────────────────────────────────────────────────

export const taskSearch = writable<string>('')

function matchesSearch(t: Task, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  return t.key.toLowerCase().includes(q) || t.status.includes(q)
}

export const filteredLiveTasks = derived(
  [liveTasks, taskSearch],
  ([$liveTasks, $taskSearch]) => $liveTasks.filter(t => matchesSearch(t, $taskSearch)),
)

export const filteredHistTasks = derived(
  [histTasks, taskSearch],
  ([$histTasks, $taskSearch]) => $histTasks.filter(t => matchesSearch(t, $taskSearch)),
)

// ── view state ───────────────────────────────────────────────────────────────

/** `sim`: the Sim panel, only on a manager over the simulated venue. */
export type View = 'tasks' | 'stacks' | 'processes' | 'graph' | 'sim' | 'activity' | 'metrics'
export type DetailTab = 'logs' | 'attempts' | 'activity'
/** `types`: the process-type graph; `instances`: live tasks and their wiring. */
export type GraphTab = 'types' | 'instances'

export const view = writable<View>('tasks')
export const activeTab = writable<DetailTab>('logs')
export const graphTab = writable<GraphTab>('types')
/** Showing the fixture of `?mock=1` instead of a manager. */
export const mock = writable<boolean>(false)

// ── log filtering ────────────────────────────────────────────────────────────

/** Which start or attempt the logs view shows. */
export const logScope = writable<LogScope>(ALL_LOGS)
export const logFilter = writable<string>('ALL')
export const hiddenLoggers = writable<string[]>([])
export const autoScroll = writable<boolean>(true)

export const filteredLogs = derived(
  [logs, logFilter, hiddenLoggers],
  ([$logs, $logFilter, $hiddenLoggers]) => {
    let result = $logs
    if ($logFilter !== 'ALL') result = result.filter(e => e.level === $logFilter)
    if ($hiddenLoggers.length) {
      result = result.filter(e => !$hiddenLoggers.some(p => e.logger.startsWith(p)))
    }
    return result
  },
)

// ── modal state ──────────────────────────────────────────────────────────────

/** `start`: pick any process and id; `modify`: restart a known task with new params. */
export type ModalMode = 'start' | 'modify'

export const showModal = writable<boolean>(false)
export const modalMode = writable<ModalMode>('start')
export const modalInitProcess = writable<string>('')
export const modalInitRunId = writable<string>('')
export const modalInitParams = writable<Record<string, unknown>>({})

export const showRestartMenu = writable<boolean>(false)

// ── websocket feed status ────────────────────────────────────────────────────

export type FeedStatus = 'connecting' | 'connected' | 'reconnecting' | 'polling'

export const feedStatus = writable<FeedStatus>('connecting')

// ── actions ──────────────────────────────────────────────────────────────────

export function openModal(procName = '') {
  modalMode.set('start')
  modalInitProcess.set(procName)
  modalInitRunId.set('')
  modalInitParams.set({})
  showModal.set(true)
}

export function openModifyModal(process: string, id: string, params: Record<string, unknown>) {
  modalMode.set('modify')
  modalInitProcess.set(process)
  modalInitRunId.set(id)
  modalInitParams.set({ ...params })
  showModal.set(true)
}

export function selectTask(key: string | null) {
  selectedKey.set(key)
  if (key) {
    // Seed the detail from list data so it never flashes "loading" for a visible task.
    task.set(get(liveTasks).find(t => t.key === key) ?? get(histTasks).find(t => t.key === key) ?? null)
    view.set('tasks')
  } else {
    task.set(null)
  }
  logs.set([])
  olderLogsAvailable.set(false)
  attempts.set([])
  activeTab.set('logs')
  logScope.set(ALL_LOGS)
  logFilter.set('ALL')
  hiddenLoggers.set([])
}
