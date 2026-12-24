// What a task's page says about it: its tries, its params as stored, and its log as runs. Pure.

import type { Attempt, LogEntry, Process, Task } from '$lib/types'
import { formFields, isBlank } from '$lib/utils'

/** How far a failed task got: "after 3 of 3 tries"; empty for one that failed on its only try. */
export function failedAfter(t: Pick<Task, 'attempt'>, proc?: Pick<Process, 'restart'> | null): string {
  const max = proc?.restart.on === 'never' ? null : proc?.restart.max_attempts
  if (max) return `after ${Math.min(t.attempt, max)} of ${max} tries`
  return t.attempt > 1 ? `after ${t.attempt} tries` : ''
}

/** A value as the engine holds it: a text as it is, anything else as JSON, nothing as "none". */
export function valueText(v: unknown): string {
  if (v === null || v === undefined) return 'none'
  return typeof v === 'string' ? v : JSON.stringify(v)
}

/** One param of a task: its key and its value as stored. */
export type ParamRow = {
  key: string
  text: string
  /** Not set on the task: this is its process's default */
  isDefault: boolean
}

/**
 * A task's params as rows, in the order of its process's schema: what is set, then what runs at its default.
 * A param the schema does not have comes after those that it has.
 */
export function paramRows(t: Pick<Task, 'params'>, proc?: Pick<Process, 'schema'> | null): ParamRow[] {
  const fields = formFields(proc)
  const known = new Set(fields.map(f => f.key))
  const set = (key: string) => !isBlank(t.params[key])
  return [
    ...fields.filter(f => set(f.key)).map(f => ({ key: f.key, text: valueText(t.params[f.key]), isDefault: false })),
    ...Object.keys(t.params).filter(k => !known.has(k) && set(k)).map(k => ({ key: k, text: valueText(t.params[k]), isDefault: false })),
    ...fields.filter(f => !set(f.key) && !isBlank(f.default)).map(f => ({ key: f.key, text: valueText(f.default), isDefault: true })),
  ]
}

// ── the log as runs ──────────────────────────────────────────────────────────

/** One run of a task (an attempt of a start) and its log lines. */
export type Run = {
  /** `start.attempt` */
  id: string
  start: number
  attempt: number
  /** Its place among the task's runs, from 1: "Run 3" */
  n: number
  /** The run in the task's record; null until that has loaded */
  info: Attempt | null
  /** Its loaded lines, newest first */
  rows: LogEntry[]
}

/**
 * A task's log as its runs, newest first: every attempt on record, with the loaded lines of each (given oldest
 * first, as the engine sends them). A run counts from the first on record, across starts by hand. What the engine
 * writes before the first attempt ("start mid/btc by cli") is with attempt 1.
 */
export function runs(lines: LogEntry[], attempts: Attempt[]): Run[] {
  const byId = new Map<string, Run>()
  const run = (start: number, attempt: number): Run => {
    const id = `${start}.${attempt}`
    if (!byId.has(id)) byId.set(id, { id, start, attempt, n: 0, info: null, rows: [] })
    return byId.get(id) as Run
  }
  for (const a of attempts) run(a.start, a.attempt).info = a
  for (const e of lines) run(e.start ?? 1, e.attempt || 1).rows.unshift(e)
  const all = [...byId.values()].sort((a, b) => a.start - b.start || a.attempt - b.attempt)
  all.forEach((r, i) => { r.n = i + 1 })
  return all.reverse()
}

/** Whether the engine holds lines of the run that are not loaded: its record counts more than are here. */
export function hasOlder(r: Run): boolean {
  return r.info !== null && r.rows.filter(e => e.attempt !== 0).length < r.info.log_count
}
