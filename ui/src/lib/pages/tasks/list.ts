// The task list: which tasks a search leaves, and in what order. Pure.

import { isLive } from '$lib/status'
import type { Task } from '$lib/types'

/** The tasks whose `text` (name, stack, state in words) holds every word of the query, in any order. */
export function searchTasks<T>(tasks: T[], query: string, text: (t: T) => string): T[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  if (words.length === 0) return tasks
  return tasks.filter(t => {
    const hay = text(t).toLowerCase()
    return words.every(w => hay.includes(w))
  })
}

/** The list in its three parts. */
export type Parts<T> = {
  /** Newest failure first, then the tasks that keep failing, by name */
  failed: T[]
  /** Up or on its way, by name */
  live: T[]
  /** Down without an error, by name: behind one row until asked for */
  stopped: T[]
}

/** Failed tasks on top, with the live ones that keep failing (`failing`, by key), then those that are up, then the stopped ones. */
export function parts<T extends Pick<Task, 'key' | 'status' | 'stopped_at'>>(tasks: T[], failing: ReadonlySet<string> = new Set()): Parts<T> {
  const byName = (a: T, b: T) => a.key.localeCompare(b.key)
  const up = tasks.filter(t => isLive(t.status)).sort(byName)
  return {
    failed: [
      ...tasks.filter(t => t.status === 'error').sort((a, b) => (b.stopped_at ?? '').localeCompare(a.stopped_at ?? '') || byName(a, b)),
      ...up.filter(t => failing.has(t.key)),
    ],
    live: up.filter(t => !failing.has(t.key)),
    stopped: tasks.filter(t => t.status === 'stopped').sort(byName),
  }
}

/** How a stopped task came to stop, in the one word a list has room for: "paused", "ended", "stopped". */
export function stopWord(words: string): string {
  return words.split(' ')[0].toLowerCase()
}
