// The outcome of the last stack write made from this dashboard, for the page of that stack to show where the
// operator looks. It lasts until the next write, or until he leaves the stack's page.

import { writable } from 'svelte/store'

export type WriteResult = {
  /** The stack written */
  name: string
  /** What was done, as a headline: "Applied again", "Paused", "Created" */
  title: string
  /** What that did to its tasks: "Started funding-collector/doge, left 1 as it was." */
  detail: string
  /** When the engine answered, ISO */
  at: string
  /** It did not go through: said in red */
  bad?: boolean
}

export const lastWrite = writable<WriteResult | null>(null)
