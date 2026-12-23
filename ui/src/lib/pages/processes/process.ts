// What the Processes pages say about a process: its one line for the list, its tasks and their counts, its params
// in words, and the lines of its declaration.

import type { Mark } from '$lib/derive'
import type { FormField, HandlerDecl, LoopDecl, Process, RequireDecl, RpcDecl, Task } from '$lib/types'
import { fieldLabel, fieldUnit, fmtIsoDuration, fmtSeconds, fmtValue, optionLabel, typeLabel } from '$lib/utils'

/** Docstrings are hard-wrapped: join lines within a paragraph, keep blank lines and list items. */
export function unwrap(doc: string): string {
  return doc.replace(/([^\n])\n(?!\n|\s*(?:[-*]|\d+\.)\s)/g, '$1 ')
}

/** A description's first sentence, on one line: what a list has room for. The rest is on the process's page. */
export function summary(description: string | null | undefined): string {
  const first = unwrap(description ?? '').split(/\n\s*\n/)[0].trim()
  // A sentence ends at a full stop followed by a capital: "0.01 is 1%" and "e.g. this" do not end one.
  const end = first.search(/\.\s+(?=[A-Z`])/)
  return end < 0 ? first : first.slice(0, end + 1)
}

/** Whether a process answers a search: by its name, its class or a word of its description. */
export function matches(p: Process, query: string): boolean {
  const q = query.trim().toLowerCase()
  return !q || [p.name, p.class_name, p.description ?? ''].some(s => s.toLowerCase().includes(q))
}

/** How many tasks of a process are live, and how many failed with no restart left. */
export type TaskCounts = { live: number, failed: number }

export function countTasks(tasks: Task[], process: string): TaskCounts {
  const own = tasks.filter(t => t.process === process)
  return {
    live: own.filter(t => t.status !== 'error' && t.status !== 'stopped').length,
    failed: own.filter(t => t.status === 'error').length,
  }
}

/** A process's mark, from its tasks: a cross when one failed, a dot when one is up, a ring when none is. */
export function processMark(tasks: Task[], process: string): Mark {
  const c = countTasks(tasks, process)
  if (c.failed) return { kind: 'fail', label: `${c.failed} failed` }
  return c.live ? { kind: 'run', label: `${c.live} running` } : { kind: 'stop', label: 'none running' }
}

const RANK: Record<Task['status'], number> = { error: 0, waiting: 1, starting: 1, stopping: 1, running: 2, stopped: 3 }

/** A process's tasks as its page lists them: failed first, then those on their way, running, stopped; by id within each. */
export function tasksOf(tasks: Task[], process: string): Task[] {
  return tasks.filter(t => t.process === process).sort((a, b) => RANK[a.status] - RANK[b.status] || a.id.localeCompare(b.id))
}

/** The processes that require `name`, with the requirement each declares. */
export function requiredBy(procs: Process[], name: string): { process: string, requirement: RequireDecl }[] {
  return procs.flatMap(p => p.declaration.requires.filter(r => r.process === name).map(requirement => ({ process: p.name, requirement })))
}

/** What a param takes, in words: "market", "decimal", "buy or sell", "list of markets". */
export function typeText(f: FormField): string {
  if (f.type === 'enum' && f.enum.length) return f.enum.map(optionLabel).join(' or ')
  if (f.type === 'boolean') return 'yes or no'
  if (f.hint === 'duration') return 'duration'
  if (f.type === 'array' && f.item) return `list of ${typeLabel(f.item)}s`
  if (f.type === 'string') return 'text'
  if (f.type === 'integer') return 'whole number'
  if (f.type === 'number' && !f.decimal) return 'number'
  return fieldLabel(f)
}

/** A param's default as the operator would write it, its unit apart; null when it has none (the param is required, or unset by default). */
export function defaultText(f: FormField): { value: string, unit?: string } | null {
  const v = f.default
  if (f.required || v === undefined || v === null) return null
  if (typeof v === 'boolean') return { value: v ? 'yes' : 'no' }
  if (typeof v === 'string' && f.hint === 'duration') {
    const [, n, unit] = /^([\d.]+)([a-z]+)$/.exec(fmtIsoDuration(v)) ?? []
    return n ? { value: n, unit } : { value: fmtIsoDuration(v) }
  }
  if (typeof v === 'object') return { value: Array.isArray(v) && v.length === 0 ? 'none' : fmtValue(v) }
  return { value: String(v), unit: fieldUnit(f)?.unit }
}

function argValue(v: unknown): string {
  return typeof v === 'string' ? `'${v}'` : fmtValue(v)
}

/** An RPC as it is called: `take(qty: Decimal, *, limit: Decimal = None) -> Fill`. */
export function fmtRpc(r: RpcDecl): string {
  const first = r.args.findIndex(a => a.keyword)
  const args = r.args.map(a => `${a.name}: ${a.type}${a.default !== undefined ? ` = ${argValue(a.default)}` : ''}`)
  if (first >= 0) args.splice(first, 0, '*')
  return `${r.name}(${args.join(', ')})${r.returns ? ` -> ${r.returns}` : ''}`
}

/** When a loop runs: "every 1s", "every self.params.every", "woken by orders.fills"; empty for one that runs on its own. */
export function loopWhen(l: LoopDecl): string {
  const every = l.every === null ? [] : [`every ${typeof l.every === 'number' ? fmtSeconds(l.every) : l.every}`]
  const wake = l.wake.length ? [`woken by ${l.wake.map(w => `${w.require}.${w.member}`).join(', ')}`] : []
  return [...every, ...wake].join(', ')
}

/** What a handler handles and how: "each item of orders.fills, in order", "the latest value of source.mid". */
export function handlerWhen(h: HandlerDecl): string {
  const what = `${h.source.require}.${h.source.member}`
  const each = h.kind === 'stream' ? `each item of ${what}, in order` : `the latest value of ${what}`
  return h.all ? `${each}, per task it requires` : each
}
