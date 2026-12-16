// Stacks in words: how a stack stands, which ones need a look, and a plan's steps, errors and warnings.

import type {
  DesiredTask, Drift, LiveTask, Plan, PlanStep, StackSpec, StackState, StackStatus,
} from './types'
import { canonical, issuesByPath } from './utils'
import type { Issues } from './utils'

/** A task's key, `process/id`. */
export function taskKey(t: { process: string, id: string }): string {
  return `${t.process}/${t.id}`
}

/** Which stack each declared task belongs to, by task key. */
export function stackOfTask(stacks: StackState[]): Record<string, string> {
  return Object.fromEntries(stacks.flatMap(s => s.spec.tasks.map(t => [taskKey(t), s.spec.name])))
}

/**
 * The stack a control action's actor names and who applied it: `stack:<name> by <actor>`, or the
 * older `stack:<name>` (by null). Null for any other actor.
 */
export function stackActor(actor: string): { stack: string, by: string | null } | null {
  if (!actor.startsWith('stack:')) return null
  const [stack, ...by] = actor.slice(6).split(' by ')
  return { stack, by: by.length > 0 ? by.join(' by ') : null }
}

/** Who paused a paused stack (`paused by ops`), or null. */
export function pausedBy(s: Pick<StackState, 'status' | 'reason'>): string | null {
  return s.status === 'paused' ? (s.reason ?? '').replace(/^paused by /, '') || null : null
}

/**
 * Paused with nothing running: quiet. A paused stack expects none of its tasks to run, so its
 * drift is the ones that do, and a drifted pause stays an alarm.
 */
export function quietPause(s: Pick<StackState, 'status' | 'reason' | 'drift'>): boolean {
  return s.status === 'paused' && s.drift.length === 0
}

/** Whether a stack needs a look: not as declared, taken over by hand, or failing to apply. */
export function alarm(s: Pick<StackState, 'status' | 'reason' | 'drift'>): boolean {
  return s.status !== 'applied' && s.status !== 'applying' && !quietPause(s)
}

/** A status in the user's words. */
export function statusWord(status: StackStatus): string {
  switch (status) {
    case 'applied': return 'As declared'
    case 'applying': return 'Applying'
    case 'drifted': return 'Drifted'
    case 'paused': return 'Paused'
    case 'detached': return 'Detached'
    case 'failed': return 'Failed'
    case 'deleting': return 'Removing'
  }
}

/** The dot and badge class of a stack: `st-<tone>` in `app.css`. */
export function statusTone(s: Pick<StackState, 'status' | 'reason' | 'drift'>): string {
  switch (s.status) {
    case 'applied': return 'st-running'
    case 'applying': return 'st-starting'
    case 'deleting': return 'st-stopping'
    case 'failed': return 'st-error'
    case 'drifted': return s.drift.some(d => d.kind === 'failed') ? 'st-error' : 'st-drifted'
    case 'paused': return quietPause(s) ? 'st-stopped' : 'st-drifted'
    case 'detached': return 'st-drifted'
  }
}

const DRIFT_WORD: Record<Drift['kind'], string> = {
  missing: 'not running',
  stopped: 'stopped',
  failed: 'failed',
  params: 'other params',
  running: 'running',
}

/** What is off with one task, in two or three words. */
export function driftWord(d: Drift): string {
  return DRIFT_WORD[d.kind]
}

/**
 * Why a stack needs a look, in one line: the engine's reason for a takeover or failure, else
 * its first drift; null when it doesn't need one.
 */
export function why(s: Pick<StackState, 'status' | 'reason' | 'drift'>): string | null {
  if (!alarm(s) && !quietPause(s)) return null
  if (quietPause(s)) return s.reason
  const more = s.drift.length > 1 ? ` (+${s.drift.length - 1} more)` : ''
  if (s.status === 'paused') return s.drift[0].message + more
  if (s.reason) return s.reason + (s.status === 'detached' && s.drift.length > 1 ? more : '')
  return s.drift.length ? s.drift[0].message + more : null
}

const KEY = /[a-z0-9][\w.-]*\/[\w.:-]+/i

/**
 * A list row's few words: why a stack needs a look (`hedger/eth other params`,
 * `maker/sol stopped by ops`, `Failed: orders/avax`), else its task count.
 */
export function rowNote(s: StackState): string {
  const extra = (n: number) => n > 1 ? ` +${n - 1}` : ''
  switch (s.status) {
    case 'applying': return 'Applying…'
    case 'deleting': return 'Removing…'
    case 'failed': {
      const key = s.reason?.match(KEY)?.[0]?.replace(/:+$/, '') ?? s.drift[0]?.key
      return key ? `Failed: ${key}` : 'Failed'
    }
    case 'paused': {
      const d = s.drift[0]
      return d ? `Paused · ${d.key} ${driftWord(d)}${extra(s.drift.length)}` : `Paused by ${pausedBy(s) ?? '?'}`
    }
    case 'detached':
      return (s.reason ?? 'Taken over by hand') + extra(s.drift.length)
    case 'drifted': {
      const d = s.drift[0]
      return d ? `${d.key} ${driftWord(d)}${extra(s.drift.length)}` : 'Drifted'
    }
    case 'applied': {
      const n = s.spec.tasks.length
      return `${n} task${n === 1 ? '' : 's'}`
    }
  }
}

const ORDER: Record<StackStatus, number> = {
  failed: 0, drifted: 1, detached: 1, paused: 1, deleting: 2, applying: 2, applied: 3,
}

/** Stacks that need a look first (failed before the rest), then by name. */
export function sortStacks(stacks: StackState[]): StackState[] {
  const rank = (s: StackState) => alarm(s) ? ORDER[s.status] : quietPause(s) ? 3 : ORDER[s.status]
  return [...stacks].sort((a, b) => rank(a) - rank(b) || a.spec.name.localeCompare(b.spec.name))
}

/** Stacks whose name, owner, description, labels or task keys contain the query. */
export function filterStacks(stacks: StackState[], query: string): StackState[] {
  const q = query.trim().toLowerCase()
  if (!q) return stacks
  return stacks.filter(s => [
    s.spec.name, s.spec.owner ?? '', s.spec.description ?? '',
    ...Object.values(s.spec.labels), ...s.spec.tasks.map(taskKey),
  ].join(' ').toLowerCase().includes(q))
}

/**
 * The write that puts a stack right, by status: resume a pause; apply again after drift, a
 * failure or a takeover; none when it is as declared. Both re-apply the declared stack.
 */
export function fixAction(s: Pick<StackState, 'status'>): 'resume' | 'reapply' | null {
  switch (s.status) {
    case 'paused': return 'resume'
    case 'drifted': case 'failed': case 'detached': return 'reapply'
    default: return null
  }
}

/** Statuses in which taking over one of its tasks by hand detaches a stack. */
export function watched(s: Pick<StackState, 'status'>): boolean {
  return s.status === 'applied' || s.status === 'drifted' || s.status === 'paused'
}

/**
 * Whether stopping (or starting) one of its tasks by hand detaches stack `s`. A stop does, but
 * while paused, where it agrees with the pause; any start does while paused, since a paused
 * stack expects none of its tasks to run.
 */
export function detaches(s: Pick<StackState, 'status'>, what: 'stop' | 'start'): boolean {
  return what === 'stop' ? watched(s) && s.status !== 'paused' : s.status === 'paused'
}

// ── declared vs running ──────────────────────────────────────────────────────

/** One declared task beside the task that runs now (if any) and what drifted. */
export type TaskRow = {
  key: string
  process: string
  id: string
  /** Declared params; null for a running task the stack doesn't declare */
  declared: Record<string, unknown> | null
  live: LiveTask | null
  drift: Drift[]
}

/**
 * The stack's declared tasks in order, then any running task it owns but doesn't declare.
 * `running` (the task feed's live tasks) gives the current status and params of a task: the
 * stack's own `live` only refreshes when its drift or status changes, so a task restarting
 * within its policy would read stale from it.
 */
export function taskRows(s: StackState, running?: Pick<LiveTask, 'process' | 'id' | 'status' | 'params'>[]): TaskRow[] {
  const current = running ? new Map(running.map(t => [taskKey(t), t])) : null
  const fresh = (t: LiveTask): LiveTask => {
    const now = current?.get(taskKey(t))
    return now ? { ...t, status: now.status, params: now.params } : t
  }
  const live = new Map(s.live.map(t => [taskKey(t), fresh(t)]))
  if (current) {
    for (const t of s.spec.tasks) {
      const now = current.get(taskKey(t))
      if (now && !live.has(taskKey(t))) live.set(taskKey(t), { process: t.process, id: t.id, status: now.status, params: now.params, stack: s.spec.name })
    }
  }
  const rows: TaskRow[] = s.spec.tasks.map(t => {
    const key = taskKey(t)
    return { key, process: t.process, id: t.id, declared: t.params, live: live.get(key) ?? null, drift: s.drift.filter(d => d.key === key) }
  })
  const declared = new Set(rows.map(r => r.key))
  for (const [key, t] of live) {
    if (!declared.has(key)) rows.push({ key, process: t.process, id: t.id, declared: null, live: t, drift: s.drift.filter(d => d.key === key) })
  }
  return rows
}

// ── plans ────────────────────────────────────────────────────────────────────

/** Steps that change something. */
export function actions(plan: Plan): PlanStep[] {
  return plan.steps.filter(s => s.action !== 'unchanged')
}

/** Whether an error prevents applying the plan. */
export function blocked(plan: Plan): boolean {
  return plan.errors.length > 0
}

export type StepGroup = {
  /** `Stop` or `Start, step n` */
  title: string
  steps: PlanStep[]
}

/** Steps that change something in the order they run: stops first, then start layer by layer. */
export function stepGroups(plan: Plan): StepGroup[] {
  const acts = actions(plan)
  const groups: StepGroup[] = []
  const stops = acts.filter(s => s.action === 'stop')
  if (stops.length) groups.push({ title: 'Stop', steps: stops })
  const layers = [...new Set(acts.filter(s => s.action !== 'stop').map(s => s.layer))].sort((a, b) => a - b)
  layers.forEach((layer, i) => {
    groups.push({
      title: layers.length > 1 ? `Start, step ${i + 1}` : 'Start',
      steps: acts.filter(s => s.action !== 'stop' && s.layer === layer),
    })
  })
  return groups
}

const VERB: Record<PlanStep['action'], [string, string]> = {
  create: ['starts', 'start'],
  restart: ['restarts', 'restart'],
  stop: ['stops', 'stop'],
  unchanged: ['keeps', 'keep'],
}

/** What a plan does, in one line: `Restarts 1 task, starts 2`. */
export function planSummary(plan: Plan): string {
  const acts = actions(plan)
  if (!acts.length) {
    if (plan.errors.length) return 'Nothing can change until the errors are fixed'
    return plan.pause ? 'Nothing to stop: no task of the stack runs'
      : plan.delete ? 'No task to stop' : 'Every task already runs as declared'
  }
  const counts = new Map<PlanStep['action'], number>()
  for (const s of acts) counts.set(s.action, (counts.get(s.action) ?? 0) + 1)
  const order: PlanStep['action'][] = ['stop', 'restart', 'create']
  const parts = order.filter(a => counts.has(a)).map((a, i) => {
    const n = counts.get(a) ?? 0
    return i === 0 ? `${VERB[a][0]} ${n} task${n === 1 ? '' : 's'}` : `${VERB[a][0]} ${n}`
  })
  const text = parts.join(', ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** Field errors of an `engine.invalid-params` error, by task key and field. */
export function paramErrors(plan: Plan | null): Record<string, Record<string, string>> {
  const out: Record<string, Record<string, string>> = {}
  for (const f of plan?.errors ?? []) {
    const key = f.data.key
    const errors = f.data.errors
    if (f.id === 'engine.invalid-params' && typeof key === 'string' && Array.isArray(errors)) {
      for (const e of errors as { loc?: unknown[], msg?: string }[]) {
        const field = String(e.loc?.[0] ?? '')
        out[key] = { ...out[key], [field]: e.msg ?? 'invalid' }
      }
    }
  }
  return out
}

/** Field issues of an `engine.invalid-stack-params` error, by `loc` path (`hedger.market`). */
export function kindIssues(plan: Plan | null): Issues {
  const f = plan?.errors.find(f => f.id === 'engine.invalid-stack-params')
  return f ? issuesByPath(f.data.errors) : {}
}

// ── editing ──────────────────────────────────────────────────────────────────

/** Whether two JSON values are equal, whatever their key order. */
export function same(a: unknown, b: unknown): boolean {
  return canonical(a) === canonical(b)
}

/** Fields whose edited value differs from the declared one. */
export function changedFields(declared: Record<string, unknown>, edited: Record<string, unknown>): string[] {
  const keys = new Set([...Object.keys(declared), ...Object.keys(edited)])
  return [...keys].filter(k => !same(declared[k], blankToUndefined(edited[k])) && !(declared[k] === undefined && blankToUndefined(edited[k]) === undefined))
}

function blankToUndefined(v: unknown): unknown {
  return v === '' || v === null ? undefined : v
}

/** Params to send: blank inputs left out, so the process's defaults apply. */
export function sendParams(values: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(values).filter(([, v]) => v !== null && v !== '' && v !== undefined))
}

/** The tasks to declare from the editor's rows, removed ones left out. */
export function desiredTasks(rows: { process: string, id: string, values: Record<string, unknown>, removed: boolean }[]): DesiredTask[] {
  return rows.filter(r => !r.removed).map(r => ({ process: r.process, id: r.id, params: sendParams(r.values) }))
}

/**
 * What differs between two versions of a stack's spec, in words: `kind`, `params`, `labels`,
 * `owner`, `description`, `tasks`.
 */
export function specChanges(a: StackSpec, b: StackSpec): string[] {
  const out: string[] = []
  if (!same(a.kind, b.kind)) out.push('kind')
  if (!same(a.params, b.params)) out.push('params')
  if (!same(a.labels, b.labels)) out.push('labels')
  if (!same(a.owner, b.owner)) out.push('owner')
  if (!same(a.description, b.description)) out.push('description')
  if (!same(a.tasks, b.tasks)) out.push('tasks')
  return out
}

export const STACK_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/
