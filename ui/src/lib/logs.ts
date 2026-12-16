// Exploring a task's logs by start and attempt.

import type { Attempt, LogEntry, Task, TaskStatus } from './types'
import { isLive } from './status'

/** Which logs the detail shows: all of them, one start, or one attempt of a start. */
export type LogScope = {
  start: null
} | {
  start: number
  /** null: the whole start, including its control lines before the first attempt */
  attempt: number | null
}

export const ALL_LOGS: LogScope = { start: null }

/** Whether a log entry belongs to the scope. */
export function inScope(e: LogEntry, scope: LogScope): boolean {
  if (scope.start === null) return true
  return e.start === scope.start && (scope.attempt === null || e.attempt === scope.attempt)
}

/** The scope as `/logs` query params. */
export function scopeQuery(scope: LogScope): { start?: number, attempt?: number } {
  if (scope.start === null) return {}
  return scope.attempt === null ? { start: scope.start } : { start: scope.start, attempt: scope.attempt }
}

export function sameScope(a: LogScope, b: LogScope): boolean {
  if (a.start === null || b.start === null) return a.start === b.start
  return a.start === b.start && a.attempt === b.attempt
}

/** Short label: `All logs`, `Start 3` or `Start 3 · attempt 2`. */
export function scopeLabel(scope: LogScope): string {
  if (scope.start === null) return 'All logs'
  return scope.attempt === null ? `Start ${scope.start}` : `Start ${scope.start} · attempt ${scope.attempt}`
}

/** `select` value of a scope, and back. */
export function scopeValue(scope: LogScope): string {
  if (scope.start === null) return 'all'
  return scope.attempt === null ? `${scope.start}` : `${scope.start}.${scope.attempt}`
}

export function parseScope(value: string): LogScope {
  if (value === 'all') return ALL_LOGS
  const [start, attempt] = value.split('.').map(Number)
  return { start, attempt: attempt === undefined ? null : attempt }
}

export type StartGroup = {
  start: number
  /** Newest first */
  attempts: Attempt[]
  started_at: string
}

/** Attempts grouped by start, newest start first. */
export function groupByStart(attempts: Attempt[]): StartGroup[] {
  const groups = new Map<number, Attempt[]>()
  for (const a of attempts) groups.set(a.start, [...(groups.get(a.start) ?? []), a])
  return [...groups.entries()]
    .sort(([a], [b]) => b - a)
    .map(([start, rows]) => {
      const sorted = rows.sort((a, b) => b.attempt - a.attempt)
      return { start, attempts: sorted, started_at: sorted[sorted.length - 1].started_at }
    })
}

/** How an attempt went, as a status for its dot and a word. */
export function outcome(a: Attempt, task: Task | null): { status: TaskStatus, label: string } {
  if (a.error) return { status: 'error', label: 'error' }
  if (a.ended_at) return { status: 'stopped', label: 'ended' }
  const current = task !== null && task.start === a.start && task.attempt === a.attempt
  if (current && isLive(task.status)) return { status: task.status, label: task.status }
  return { status: 'running', label: 'open' }
}

/** Attempts with a live entry counted in its attempt's `log_count`. */
export function countLog(attempts: Attempt[], e: LogEntry): Attempt[] {
  const i = attempts.findIndex(a => a.start === e.start && a.attempt === e.attempt)
  if (i < 0) return attempts
  const next = [...attempts]
  next[i] = { ...next[i], log_count: next[i].log_count + 1 }
  return next
}
