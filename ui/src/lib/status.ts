// Task statuses: which are live, and how each is labelled and explained.

import type { TaskStatus } from './types'

const LIVE: ReadonlySet<TaskStatus> = new Set(['starting', 'waiting', 'running', 'stopping'])

/** Whether a task hasn't finished (it may still be stopped). */
export function isLive(status: TaskStatus): boolean {
  return LIVE.has(status)
}

/** Whether a stop request makes sense: live and not already cleaning up. */
export function isStoppable(status: TaskStatus): boolean {
  return isLive(status) && status !== 'stopping'
}
