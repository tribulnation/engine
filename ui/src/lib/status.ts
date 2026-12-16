// Task statuses: which are live, and how each is labelled and explained.

import type { ControlActionKind, StopReason, TaskStatus } from './types'

const LIVE: ReadonlySet<TaskStatus> = new Set(['starting', 'waiting', 'running', 'stopping'])

/** Whether a task hasn't finished (it may still be stopped). */
export function isLive(status: TaskStatus): boolean {
  return LIVE.has(status)
}

/** Whether a stop request makes sense: live and not already cleaning up. */
export function isStoppable(status: TaskStatus): boolean {
  return isLive(status) && status !== 'stopping'
}

export const STATUS_HINT: Record<TaskStatus, string> = {
  starting: 'An attempt is scheduled, or waiting out its restart delay',
  waiting: 'Waiting for its requirements to hold',
  running: 'Inside run()',
  stopping: 'Running its shutdown cleanup',
  stopped: 'Ended by an explicit stop or engine shutdown',
  error: 'Ended by an error, with no restart left',
}

export const STOP_REASON_LABEL: Record<StopReason, string> = {
  requested: 'requested',
  error: 'error',
  dependency: 'lost dependency',
  shutdown: 'engine shutdown',
}

export const ACTION_LABEL: Record<ControlActionKind, string> = {
  start: 'started',
  'auto-start': 'auto-started',
  stop: 'stopped',
  'auto-stop': 'auto-stopped',
  restart: 'restarted',
}
