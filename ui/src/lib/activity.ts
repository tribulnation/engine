// Who did what, as one kind of row for the Activity page (drawn by lib/ui/ActivityList.svelte); a stack's History reads
// the same stored entries.
//
// Where the rows come from:
//   - the engine's stored audit (`fetchAudit`; `fetchStackAudit` for one stack): what
//     people and tools did, which survives a reload, the task and the stack;
//   - the live feed (`controlFeed`): what the engine did on its own (auto-starts and auto-stops, stops that cascade).
//     Nothing stores these, so they show only while the page stays open.
// A task that gave up after its last attempt, or finished, is in neither: that is on the task itself.

import { get, writable } from 'svelte/store'
import type { Readable } from 'svelte/store'
import { describeError, fetchAudit, fetchStackAudit } from './api'
import { stackActor } from './stacks'
import { controlFeed, stacks } from './stores'
import type { ApplyResult, AuditEntry, ControlAction, StoredAction, TaskAuditEntry } from './types'
import type { IconName } from './ui/icons'
import { holdStill } from './ui/motion'

export type ActivityRow = {
  /** Unique within a list */
  id: string
  /** ISO time */
  ts: string
  /** Who did it, as they named themselves (`ana`, `cli`, `ui`); `engine` for what it did on its own */
  actor: string
  /** In the past tense, to read between the actor and the name: "stopped", "applied", "gave up on" */
  verb: string
  icon: IconName
  /** `bad` for what was refused or failed, `warn` for a takeover that detached a stack */
  tone: 'bad' | 'warn' | 'quiet'
  /** What it was done to */
  kind: 'task' | 'stack'
  name: string
  /** What came of it, in a few words: "started 2 tasks", "refused: …"; empty when the verb says it all */
  note: string
  /** The stored entry behind the row (a stack's has its plan); null for a row of the live feed */
  entry: StoredAction | null
}

/** The engine itself, as an actor. */
export const ENGINE = 'engine'

const TOOLS = new Set(['cli', 'ui', 'api', 'mcp'])

const TASK_VERB: Record<TaskAuditEntry['action'], [string, IconName]> = {
  start: ['started', 'play'],
  restart: ['restarted', 'arrow-clockwise'],
  stop: ['stopped', 'stop-circle'],
}

function taskRow(e: TaskAuditEntry): ActivityRow {
  const deleted = e.action === 'stop' && e.params?.purge === true
  const [verb, icon] = deleted ? ['deleted', 'trash' as const] : TASK_VERB[e.action]
  return {
    id: `task:${e.ts}:${e.process}/${e.id}:${e.action}`,
    ts: e.ts,
    actor: e.door ? `${e.actor} via ${e.door}` : e.actor,
    verb, icon,
    tone: e.outcome === 'refused' ? 'bad' : 'quiet',
    kind: 'task',
    name: `${e.process}/${e.id}`,
    note: e.outcome === 'refused' ? `refused: ${e.error ?? 'no reason given'}` : e.outcome === 'pending' ? 'no outcome recorded' : '',
    entry: e,
  }
}

const STACK_VERB: Record<AuditEntry['action'], [string, IconName]> = {
  apply: ['applied', 'arrow-clockwise'],
  reapply: ['applied', 'arrow-clockwise'],
  resume: ['resumed', 'play'],
  pause: ['paused', 'pause-circle'],
  delete: ['removed', 'trash'],
  detach: ['detached', 'link'],
}

const DONE: Record<ApplyResult['steps'][number]['action'], string> = {
  stop: 'stopped', restart: 'restarted', create: 'started', unchanged: 'left as it was',
}

/** What an apply did, in the past tense: "stopped 1 task, started 2"; "nothing to change" when it did nothing. */
export function resultSummary(result: ApplyResult): string {
  if (!result.ok) return `failed: ${result.reason ?? result.steps.find(s => s.outcome === 'failed')?.error ?? 'no reason given'}`
  const count = (action: keyof typeof DONE) => result.steps.filter(s => s.action === action && s.outcome === 'done').length
  const parts = (['stop', 'restart', 'create'] as const).filter(a => count(a) > 0)
    .map((a, i) => i === 0 ? `${DONE[a]} ${count(a)} task${count(a) === 1 ? '' : 's'}` : `${DONE[a]} ${count(a)}`)
  return parts.join(', ') || 'nothing to change'
}

function stackRow(e: AuditEntry, again = false): ActivityRow {
  // A stack taken away without a task stopped was released: "removed" is the word for the one that stops them.
  const released = e.action === 'delete' && !!e.result?.ok && !e.result.steps.some(s => s.action !== 'unchanged' && s.outcome === 'done')
  const [verb, icon] = again ? ['applied again', 'arrow-clockwise' as const] : released ? ['released', 'trash' as const] : STACK_VERB[e.action]
  const came = released ? '' : e.result ? resultSummary(e.result) : e.note ?? ''
  return {
    id: `stack:${e.ts}:${e.stack}:${e.action}`,
    ts: e.ts,
    actor: e.actor,
    verb, icon,
    tone: e.result && !e.result.ok ? 'bad' : e.action === 'detach' ? 'warn' : 'quiet',
    kind: 'stack',
    name: e.stack,
    // The engine applies every stack again when it starts (`reapply`).
    note: e.action === 'reapply' ? `on its start: ${came}` : came,
    entry: e,
  }
}

/**
 * The engine stores "Apply again" on a drifted or detached stack as a `resume`, like the resume of a pause. Which one it
 * was shows in what came before it on the same stack: only a `resume` that follows a `pause` resumed anything. One
 * whose predecessor is not in the list (history is capped) keeps the stored word.
 */
function appliedAgain(stored: StoredAction[]): Set<StoredAction> {
  const again = new Set<StoredAction>()
  const last = new Map<string, AuditEntry['action']>()
  const stacks = stored.filter((e): e is AuditEntry => 'stack' in e).sort((a, b) => Date.parse(a.ts) - Date.parse(b.ts))
  for (const e of stacks) {
    const before = last.get(e.stack)
    if (e.action === 'resume' && before !== undefined && before !== 'pause') again.add(e)
    last.set(e.stack, e.action)
  }
  return again
}

/** What a stack's entry did to one task: a row for the step that stopped, restarted or started it, if any. */
function stepRow(e: AuditEntry, task: string): ActivityRow[] {
  const step = e.result?.steps.find(s => s.key === task && s.action !== 'unchanged' && s.outcome !== 'skipped')
  if (!step) return []
  const failed = step.outcome === 'failed'
  return [{
    id: `step:${e.ts}:${e.stack}:${step.action}`,
    ts: e.ts,
    actor: e.actor,
    verb: DONE[step.action],
    icon: step.action === 'stop' ? 'stop-circle' : step.action === 'restart' ? 'arrow-clockwise' : 'play',
    tone: failed ? 'bad' : 'quiet',
    kind: 'task',
    name: task,
    note: failed ? `with stack ${e.stack}, failed: ${step.error ?? 'no reason given'}` : `with stack ${e.stack}`,
    entry: e,
  }]
}

/** Whether nothing stores a control action: the engine did it on its own, or it followed from another task's stop. */
function unstored(a: ControlAction): boolean {
  return a.action === 'auto-start' || a.action === 'auto-stop' || a.cause !== null || a.actor === 'runtime' || a.actor === 'config'
}

function liveRow(a: ControlAction): ActivityRow {
  const stops = a.action === 'stop' || a.action === 'auto-stop'
  const by = stackActor(a.actor)
  const note = a.cause ? `because ${a.cause} stopped`
    : a.action === 'auto-start' ? `${a.actor} requires it`
    : a.action === 'auto-stop' ? 'nothing requires it any more'
    : a.actor === 'config' ? 'declared in engine.toml'
    : by ? `with stack ${by.stack}` : ''
  return {
    id: `live:${a.ts}:${a.key}:${a.action}`,
    ts: a.ts,
    actor: ENGINE,
    verb: stops ? 'stopped' : a.action === 'restart' ? 'restarted' : 'started',
    icon: stops ? 'stop-circle' : a.action === 'restart' ? 'arrow-clockwise' : 'play',
    tone: 'quiet',
    kind: 'task',
    name: a.key,
    note,
    entry: null,
  }
}

/**
 * The rows of a list, newest first: the stored entries, plus those of the live feed that nothing stores.
 * With `task`, the rows of that one task: a stack's entry becomes what it did to the task (nothing, often), and
 * only the task's own actions are taken from the feed.
 */
export function activityRows(stored: StoredAction[], live: ControlAction[] = [], task?: string): ActivityRow[] {
  const again = appliedAgain(stored)
  const rows = [
    ...stored.flatMap(e => !('stack' in e) ? [taskRow(e)] : task ? stepRow(e, task) : [stackRow(e, again.has(e))]),
    ...live.filter(a => unstored(a) && (!task || a.key === task)).map(liveRow),
  ].sort((a, b) => Date.parse(b.ts) - Date.parse(a.ts))
  // Two entries of one instant on one thing are rare but real; a list needs one id each.
  const seen = new Map<string, number>()
  return rows.map(r => {
    const n = seen.get(r.id) ?? 0
    seen.set(r.id, n + 1)
    return n ? { ...r, id: `${r.id}#${n}` } : r
  })
}

export type History = {
  /** Null until the engine first answers */
  entries: StoredAction[] | null
  /** Why the last load failed; the entries it had stay */
  error: string
}

export type HistoryStore = Readable<History> & {
  /** Load it again now (a retry) */
  reload: () => Promise<void>
}

/**
 * Stored history for as long as something on the page reads it: loaded then, and again after every action on the
 * live feed and every change of a stack.
 */
function stored(fetch: () => Promise<StoredAction[]>): HistoryStore {
  const state = writable<History>({ entries: null, error: '' }, () => {
    // The audit gets an action's outcome a moment after the feed announces it.
    let timer: ReturnType<typeof setTimeout> | undefined
    let first = true
    const soon = () => {
      if (first) return
      clearTimeout(timer)
      timer = setTimeout(reload, 400)
    }
    const stop = [controlFeed.subscribe(soon), stacks.subscribe(soon)]
    first = false
    void reload()
    return () => {
      clearTimeout(timer)
      stop.forEach(s => s())
    }
  })
  async function reload() {
    try {
      const entries = await fetch()
      // The first load re-sorts rows that were laid out without it: they take their place at once.
      if (get(state).entries === null) holdStill()
      state.set({ entries, error: '' })
    } catch (e) {
      state.update(h => ({ ...h, error: describeError(e) }))
    }
  }
  return { subscribe: state.subscribe, reload }
}

/** The engine's whole stored history, newest first (the Activity page, and how a stopped task came to stop). */
export const history = stored(() => fetchAudit())

/** One stack's stored history. */
export function stackHistory(name: string): HistoryStore {
  return stored(() => fetchStackAudit(name))
}
