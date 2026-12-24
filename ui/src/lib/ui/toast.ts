// Toasts: a short line about something whose result is not on screen, and the undo of a reversible action.

import { get, writable } from 'svelte/store'

export type Toast = {
  id: number
  message: string
  /** `bad` for a failure that has no place of its own on the page */
  tone: 'good' | 'bad'
  /** Takes the action back; the toast then stays up for 8 s instead of 5 */
  undo?: () => unknown
}

export const toasts = writable<Toast[]>([])

let last = 0
/** The clock of each toast that is on its way out. */
const clocks = new Map<number, ReturnType<typeof setTimeout>>()

/** Show a toast; it leaves by itself. Returns its id. */
export function toast(message: string, options: { tone?: Toast['tone'], undo?: Toast['undo'] } = {}): number {
  const id = ++last
  toasts.update(all => [...all, { id, message, tone: options.tone ?? 'good', undo: options.undo }])
  release(id)
  return id
}

export function dismiss(id: number) {
  hold(id)
  toasts.update(all => all.filter(t => t.id !== id))
}

/** Stop a toast's clock: while it is pointed at, has the focus or its undo runs, it stays. */
export function hold(id: number) {
  clearTimeout(clocks.get(id))
  clocks.delete(id)
}

/** Start its clock again, from the full time; nothing happens while it is already running. */
export function release(id: number) {
  const t = get(toasts).find(x => x.id === id)
  if (t && !clocks.has(id)) clocks.set(id, setTimeout(() => dismiss(id), t.undo ? 8000 : 5000))
}
