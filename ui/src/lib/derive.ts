// What the dashboard says about tasks and stacks, derived in one place so every page says the same: the mark each
// carries, why it is not as it should be in one line, and how each status reads.

import { AUDIT_LIMIT } from './api'
import type { ControlAction, Health, Process, StackState, StoredAction, Task } from './types'
import type { FeedStatus } from './stores'
import { alarm, pausedBy, quietPause, stackActor } from './stacks'
import { isLive } from './status'

/** What a state means to the operator; picks the colour. `quiet` is normal and stays grey. */
export type Tone = 'bad' | 'warn' | 'good' | 'info' | 'quiet'

/** A state in words, with its tone. */
export type Wording = {
  word: string
  tone: Tone
}

// ── reasons ──────────────────────────────────────────────────────────────────

/** A list's error line holds this many characters whole; a longer one stops at a clause. */
const REASON_MAX = 120

/**
 * An error in one line, for lists: its first line, whole when it is short. A long one stops at the last clause that
 * fits (before a `: ` outside brackets); the task's page has all of it.
 */
export function shortReason(error: string | null | undefined): string {
  const first = (error ?? '').split('\n')[0].trim()
  if (first.length <= REASON_MAX) return first
  let depth = 0
  let cut = 0
  for (let i = 0; i < REASON_MAX; i++) {
    const c = first[i]
    if (c === '(' || c === '[' || c === '{') depth++
    else if (c === ')' || c === ']' || c === '}') depth = Math.max(0, depth - 1)
    else if (c === ':' && first[i + 1] === ' ' && depth === 0) cut = i
  }
  // The exception's name alone says nothing: then the line wraps instead.
  return first.slice(0, cut).includes(': ') ? first.slice(0, cut) : first
}

const DRIFT: Record<StackState['drift'][number]['kind'], string> = {
  missing: 'is not running',
  stopped: 'is stopped',
  failed: 'failed',
  params: 'runs with other params',
  running: 'is running',
}

/**
 * Why a stack is not as declared, in one line for a list: "funding-collector/doge failed", "spread-watch/eth-kraken
 * stopped by cli". Null for one that is as declared, or paused with nothing running.
 */
export function stackWhy(s: StackState): string | null {
  if (!alarm(s)) return null
  if ((s.status === 'detached' || s.status === 'failed') && s.reason) return s.reason
  const drift = s.drift.map(d => `${d.key} ${DRIFT[d.kind]}`)
  if (drift.length > 2) return `${drift.length} of ${s.spec.tasks.length} tasks are not as declared`
  return drift.join(', ') || s.reason || (s.status === 'failed' ? 'the last apply failed' : 'not as declared')
}

// ── marks ────────────────────────────────────────────────────────────────────

/** The shape of a state: a dot (runs), a cross (failed), a triangle (needs a look), a ring (stopped), a turning arc (changing). */
export type MarkKind = 'run' | 'fail' | 'warn' | 'stop' | 'busy'

/** A task's or stack's state as its mark, with the words a screen reader and a hover get. */
export type Mark = {
  kind: MarkKind
  label: string
}

type Lived = Pick<Task, 'status' | 'attempt' | 'stop_reason' | 'started_at'>

/**
 * A live task the engine restarted after an error, as "try 2 of 3"; null on its first try, and for one that was
 * restarted with a task it requires (the engine says which: `stop_reason`).
 */
export function tries(t: Pick<Task, 'status' | 'attempt' | 'stop_reason'>, proc?: Pick<Process, 'restart'> | null): string | null {
  if (!isLive(t.status) || t.attempt < 2 || t.stop_reason !== 'error') return null
  const max = proc?.restart.max_attempts
  // Recoveries of a lost requirement count as attempts but not against the limit, so the number can pass it.
  return max && t.attempt <= max ? `try ${t.attempt} of ${max}` : `try ${t.attempt}`
}

/**
 * Whether a live task keeps failing now: its last try ended in an error, and this one has not yet run for as long as
 * the engine itself asks before it counts a task as recovered (its process's `reset_after`).
 */
export function failing(t: Lived, proc?: Pick<Process, 'restart'> | null, now = Date.now()): boolean {
  if (!isLive(t.status) || t.attempt < 2 || t.stop_reason !== 'error') return false
  if (t.status !== 'running' || !t.started_at) return true
  return now - Date.parse(t.started_at) < (proc?.restart.reset_after ?? 60) * 1000
}

/** A task's mark, only from what the engine states: its status, and that it is being restarted after errors. */
export function taskMark(t: Lived, proc?: Pick<Process, 'restart'> | null, now = Date.now()): Mark {
  switch (t.status) {
    case 'running': return failing(t, proc, now) ? { kind: 'warn', label: 'restarting after errors' } : { kind: 'run', label: 'running' }
    case 'starting': return { kind: 'busy', label: t.attempt > 1 ? 'restarting' : 'starting' }
    case 'stopping': return { kind: 'busy', label: 'stopping' }
    case 'waiting': return { kind: 'warn', label: 'waiting for what it requires' }
    case 'error': return { kind: 'fail', label: 'failed' }
    case 'stopped': return { kind: 'stop', label: 'stopped' }
  }
}

/** A stack's mark: a dot as declared, a cross drifted or failed, a triangle detached, a ring paused. */
export function stackMark(s: StackState): Mark {
  const label = stackStatus(s).word.toLowerCase()
  switch (s.status) {
    case 'applied': return { kind: 'run', label }
    case 'applying': case 'deleting': return { kind: 'busy', label }
    case 'failed': case 'drifted': return { kind: 'fail', label }
    case 'detached': return { kind: 'warn', label }
    case 'paused': return { kind: quietPause(s) ? 'stop' : 'warn', label }
  }
}

// ── status wording ───────────────────────────────────────────────────────────

/**
 * How a stopped task came to stop, to read after its name: "stopped by cli", "paused with its stack", "ended on its
 * own". The engine's status is the same for a hand stop and a task that finished, so who stopped it decides: the
 * live feed says so the moment it happens, the stored history ever after, and when the whole history holds no stop
 * of it, nobody did. `history` is the engine's stored history, newest first, or null while it loads; a history that
 * may be cut gives plain "stopped".
 */
export function stopWords(t: Task, stack: StackState | null, history: StoredAction[] | null, feed: ControlAction[] = []): string {
  if (t.stop_reason === 'dependency') return 'stopped because a task it requires stopped'
  if (t.stop_reason === 'shutdown') return 'stopped with the engine'
  if (stack && quietPause(stack)) return 'paused with its stack'
  const from = t.started_at ? Date.parse(t.started_at) : 0
  const mine = feed.filter(a => a.key === t.key && Date.parse(a.ts) >= from)
  // Stopped with a task it requires: the engine names that one.
  const caused = mine.find(a => (a.action === 'stop' || a.action === 'auto-stop') && a.cause)
  if (caused) return `stopped because ${caused.cause} stopped`
  const live = mine.find(a => a.action === 'stop' && !a.cause)
  if (live) {
    const viaStack = stackActor(live.actor)
    return viaStack ? `stopped with stack ${viaStack.stack}${viaStack.by ? ` by ${viaStack.by}` : ''}` : `stopped by ${live.actor}`
  }
  for (const e of history ?? []) {
    if (Date.parse(e.ts) < from) break
    if ('stack' in e) {
      if (e.result?.steps.some(s => s.key === t.key && s.action === 'stop' && s.outcome === 'done')) return `stopped with stack ${e.stack} by ${e.actor}`
    } else if (`${e.process}/${e.id}` === t.key && e.action === 'stop' && e.outcome === 'done') {
      return `stopped by ${e.actor}`
    }
  }
  // No stop of its own is stored for a task that stopped with one it requires; its detached stack says whose stop it was.
  if (stack?.status === 'detached' && stack.reason?.startsWith(`${t.key} stopped by `)) return stack.reason.slice(t.key.length + 1)
  return history && history.length < AUDIT_LIMIT ? 'ended on its own' : 'stopped'
}

/**
 * A task's status in the operator's words. `stack` is the stack that declares it, and `stopped` how a stopped task
 * came to stop (`stopWords`), which say more about a stop ("Paused with its stack", "Stopped by cli", "Ended on its
 * own"). Pages read it through `$statusOf` (live.ts), which knows both, so each says the same.
 */
export function taskStatus(t: Task, stack?: StackState | null, stopped?: string | null): Wording {
  switch (t.status) {
    case 'running': return { word: 'Running', tone: 'good' }
    case 'starting': return { word: t.attempt > 1 ? `Restarting, attempt ${t.attempt}` : 'Starting', tone: 'info' }
    case 'waiting': return { word: 'Waiting for its requirements', tone: 'warn' }
    case 'stopping': return { word: 'Stopping', tone: 'info' }
    case 'error': return { word: 'Failed', tone: 'bad' }
    case 'stopped': {
      const words = stopped ?? stopWords(t, stack ?? null, null)
      return { word: words.charAt(0).toUpperCase() + words.slice(1), tone: t.stop_reason === 'dependency' ? 'warn' : 'quiet' }
    }
  }
}

/** A stack's status in the operator's words: "As declared", "Drifted", "Paused by ops". */
export function stackStatus(s: StackState): Wording {
  switch (s.status) {
    case 'applied': return { word: 'As declared', tone: 'quiet' }
    case 'applying': return { word: 'Applying', tone: 'info' }
    case 'deleting': return { word: 'Removing', tone: 'info' }
    case 'failed': return { word: 'Failed', tone: 'bad' }
    case 'drifted': return { word: 'Drifted', tone: 'bad' }
    case 'detached': return { word: 'Detached', tone: 'warn' }
    case 'paused': {
      const by = pausedBy(s)
      return { word: by ? `Paused by ${by}` : 'Paused', tone: quietPause(s) ? 'quiet' : 'warn' }
    }
  }
}

// ── time ─────────────────────────────────────────────────────────────────────

/** How long since, precise near and coarse far: the figure and its unit apart ("2", "min"). */
export function since(iso: string, now: number): { n: string, unit: string } {
  const s = Math.max(0, (now - Date.parse(iso)) / 1000)
  if (s < 60) return { n: String(Math.floor(s)), unit: 's' }
  if (s < 3600) return { n: String(Math.floor(s / 60)), unit: 'min' }
  if (s < 86400) return { n: String(Math.floor(s / 3600)), unit: 'h' }
  return { n: String(Math.floor(s / 86400)), unit: 'd' }
}

/** How long ago ("2", "min ago"); "just now" has no figure. */
export function ago(iso: string, now: number): { n: string, unit: string } {
  const a = since(iso, now)
  return a.unit === 's' && Number(a.n) < 10 ? { n: '', unit: 'just now' } : { n: a.n, unit: `${a.unit} ago` }
}

// ── connection ───────────────────────────────────────────────────────────────

/**
 * How the dashboard is connected to the manager. `offline` means the manager stopped answering and what is on screen
 * is stale; the others are fine or on their way.
 */
export type Connection = 'connecting' | 'live' | 'polling' | 'reconnecting' | 'offline'

export function connection(health: Health['status'], feed: FeedStatus, loaded: boolean): Connection {
  if (health === 'offline') return 'offline'
  if (feed === 'connected') return 'live'
  if (feed === 'polling') return 'polling'
  return loaded ? 'reconnecting' : 'connecting'
}
