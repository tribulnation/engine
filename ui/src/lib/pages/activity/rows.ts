// The Activity page's rows: which a search leaves, under which day each goes, and which are new.

import type { ActivityRow } from '$lib/activity'
import type { StoredAction } from '$lib/types'

/** The rows that hold every word of `q`, in who did it, what they did, to what, or what came of it. */
export function search(rows: ActivityRow[], q: string): ActivityRow[] {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return rows
  return rows.filter(r => {
    const line = `${r.actor} ${r.verb} ${r.name} ${r.note}`.toLowerCase()
    return words.every(w => line.includes(w))
  })
}

/** "Today", "Yesterday", then the weekday and the date. */
function dayLabel(d: Date, now: Date): string {
  const days = Math.round((new Date(now).setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 86_400_000)
  if (days === 0) return 'Today'
  if (days === 1) return 'Yesterday'
  return d.toLocaleDateString('en', { weekday: 'short', month: 'short', day: 'numeric' })
}

/** Rows (newest first) under the day each happened. */
export function byDay(rows: ActivityRow[], now: Date): { day: string, rows: ActivityRow[] }[] {
  const days: { day: string, rows: ActivityRow[] }[] = []
  for (const r of rows) {
    const day = dayLabel(new Date(r.ts), now)
    if (days[days.length - 1]?.day === day) days[days.length - 1].rows.push(r)
    else days.push({ day, rows: [r] })
  }
  return days
}

function entryKey(e: StoredAction): string {
  return 'stack' in e ? `stack:${e.ts}:${e.stack}:${e.action}` : `task:${e.ts}:${e.process}/${e.id}:${e.action}`
}

/** The current history with the older entries a longer fetch brought, each entry once. */
export function withOlder(current: StoredAction[], older: StoredAction[]): StoredAction[] {
  const have = new Set(current.map(entryKey))
  return [...current, ...older.filter(e => !have.has(entryKey(e)))]
}

/** Rows that arrived since `shown` was put on screen. */
export function arrivals(shown: ActivityRow[], latest: ActivityRow[]): ActivityRow[] {
  const have = new Set(shown.map(r => r.id))
  return latest.filter(r => !have.has(r.id))
}
