// Stacks in words: how a stack stands, which ones need a look, and a plan's steps, errors and warnings.

import type { ApplyResult, Drift, LiveTask, Plan, PlanStep, StackSpec, StackState, StackStatus, StepAction, StepOutcome } from './types'
import { canonical } from './utils'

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

/** What is off with one task, to read after its name: the first line of the engine's message, without the key it starts with. */
export function driftLine(d: Drift): string {
  if (d.kind === 'params') return 'runs with other params'
  const first = d.message.split('\n')[0].trim()
  return first.startsWith(`${d.key} `) ? first.slice(d.key.length + 1) : first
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

/**
 * What "detached" means for a stack, after its name: "btc-quote will no longer be kept as declared, until you apply it
 * again". Said wherever a write is about to detach one, instead of the engine's word.
 */
export const DETACH_MEANS = 'will no longer be kept as declared, until you apply it again'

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

function stepSig(s: PlanStep): string {
  return `${s.action} ${s.key} ${canonical(s.diff)}`
}

/**
 * What differs between the plan that was reviewed and the one the engine answered with instead: the keys of the
 * steps that are new or do something else now, and the steps that are gone.
 */
export function planChanges(reviewed: Plan, now: Plan): { added: Set<string>, dropped: PlanStep[] } {
  const before = new Set(actions(reviewed).map(stepSig))
  const after = new Set(actions(now).map(stepSig))
  return {
    added: new Set(actions(now).filter(s => !before.has(stepSig(s))).map(s => s.key)),
    dropped: actions(reviewed).filter(s => !after.has(stepSig(s))),
  }
}

function tasks(n: number): string {
  return `${n} task${n === 1 ? '' : 's'}`
}

const DID: Record<StepAction, string> = { stop: 'stopped', restart: 'restarted', create: 'started', unchanged: 'left' }

/**
 * What an apply did, as a sentence for where the result shows: tasks by name up to two of a kind, else counted.
 * `Started funding-collector/doge, left 1 as it was.` A step that failed or was skipped is not in it.
 */
export function doneSentence(result: Pick<ApplyResult, 'steps'>): string {
  const done = (a: StepAction) => result.steps.filter(s => s.action === a && s.outcome === 'done')
  const parts = (['stop', 'restart', 'create'] as const).filter(a => done(a).length > 0).map(a => {
    const keys = done(a).map(s => s.key)
    return `${DID[a]} ${keys.length <= 2 ? keys.join(' and ') : tasks(keys.length)}`
  })
  const stays = done('unchanged').length
  if (!parts.length) return stays ? 'Nothing had to change.' : 'Done.'
  if (stays) parts.push(`left ${stays} as ${stays === 1 ? 'it was' : 'they were'}`)
  const text = parts.join(', ')
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`
}

/** How a step went, once applied. */
export function outcomes(result: ApplyResult | null): Map<string, StepOutcome> {
  return new Map((result?.steps ?? []).map(o => [o.key, o]))
}

// ── editing ──────────────────────────────────────────────────────────────────

/** Whether two JSON values are equal, whatever their key order. */
export function same(a: unknown, b: unknown): boolean {
  return canonical(a) === canonical(b)
}

/** Params to send: blank inputs left out, so the process's defaults apply. */
export function sendParams(values: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(values).filter(([, v]) => v !== null && v !== '' && v !== undefined))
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
