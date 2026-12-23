// A task's log: which start or attempt a line belongs to, how an attempt went, what a search finds, and how a long
// message folds.

import type { Attempt, LogEntry, Task } from './types'
import type { Wording } from './derive'
import { taskStatus } from './derive'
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

/** How an attempt went, in a word: "Failed", "Ended" (it stopped, was restarted or finished), or the task's own status while it is the one running. */
export function outcome(a: Attempt, task: Task | null): Wording {
  if (a.error) return { word: 'Failed', tone: 'bad' }
  if (a.ended_at) return { word: 'Ended', tone: 'quiet' }
  const current = task !== null && task.start === a.start && task.attempt === a.attempt
  return current && isLive(task.status) ? taskStatus(task) : { word: 'Running', tone: 'good' }
}

/** Attempts with a live entry counted in its attempt's `log_count`. */
export function countLog(attempts: Attempt[], e: LogEntry): Attempt[] {
  const i = attempts.findIndex(a => a.start === e.start && a.attempt === e.attempt)
  if (i < 0) return attempts
  const next = [...attempts]
  next[i] = { ...next[i], log_count: next[i].log_count + 1 }
  return next
}

// ── a line ───────────────────────────────────────────────────────────────────

const TRACEBACK = /^Traceback \(most recent call last\):$/m

/** A message as a line of the log shows it: what to read at once, and what waits behind a disclosure with its label. */
export type Folded = {
  text: string
  /** The traceback, or the lines after the first of a long message; null when the message shows whole */
  more: string | null
  /** What the disclosure reveals: "Traceback, 5 lines", "11 more lines" */
  label: string
}

/** A message of more lines than this shows its first line, the rest behind a disclosure. */
const LONG = 4

function count(n: number): string {
  return `${n} line${n === 1 ? '' : 's'}`
}

/** "Traceback, 5 lines" */
export function tracebackLabel(traceback: string): string {
  return `Traceback, ${count(traceback.trim().split('\n').length)}`
}

/**
 * Fold a message: a Python traceback in it goes behind a disclosure, and so do the lines after the first of a
 * message longer than four lines. A long single line is not cut: it wraps.
 */
export function foldMessage(msg: string): Folded {
  const m = TRACEBACK.exec(msg)
  if (m) {
    const more = msg.slice(m.index).trimEnd()
    // Logged with nothing before it: the exception, its last line, is what happened.
    const text = msg.slice(0, m.index).trim() || more.split('\n').pop()!.trim()
    return { text, more, label: tracebackLabel(more) }
  }
  const lines = msg.trimEnd().split('\n')
  if (lines.length <= LONG) return { text: msg, more: null, label: '' }
  return { text: lines[0], more: lines.slice(1).join('\n'), label: `${count(lines.length - 1).replace(' line', ' more line')}` }
}

/** The words of a search that leave lines out: each `-word` after a space or at the start (`-httpx -debug`). */
const WITHOUT = /(?:^|\s)-(\S+)/g

/** The text a search looks for, without its `-word`s. */
export function searchText(q: string): string {
  return q.replace(WITHOUT, ' ').trim()
}

/**
 * Whether a search finds a line: its text in the line's message, level or logger, whatever the case, and none of
 * its `-word`s in them. `-httpx` hides a logger, `-debug` a level.
 */
export function matches(e: LogEntry, q: string): boolean {
  const hay = [e.msg, e.level, e.logger].map(t => t.toLowerCase())
  const needle = searchText(q).toLowerCase()
  const without = [...q.matchAll(WITHOUT)].map(m => m[1].toLowerCase())
  return (!needle || hay.some(t => t.includes(needle))) && !without.some(w => hay.some(t => t.includes(w)))
}

/** A text cut where the search hits it, to mark the hits. */
export function markHits(text: string, q: string): { text: string, hit: boolean }[] {
  const needle = searchText(q).toLowerCase()
  if (!needle) return [{ text, hit: false }]
  const parts: { text: string, hit: boolean }[] = []
  const low = text.toLowerCase()
  let at = 0
  for (let i = low.indexOf(needle); i >= 0; i = low.indexOf(needle, at)) {
    if (i > at) parts.push({ text: text.slice(at, i), hit: false })
    parts.push({ text: text.slice(i, i + needle.length), hit: true })
    at = i + needle.length
  }
  if (at < text.length) parts.push({ text: text.slice(at), hit: false })
  return parts
}
