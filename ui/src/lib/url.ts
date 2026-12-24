// View state in the URL: a tab, a filter or a search is a query parameter, so reload, Back and a pasted link keep it.

import { derived, get } from 'svelte/store'
import type { Writable } from 'svelte/store'
import { goto } from '$app/navigation'
import { page } from '$app/stores'

/** The URL being written. It is kept until its navigation has settled, so a param set meanwhile builds on it and both land. */
let next: URL | null = null
/** Whether a navigation to `next` is waiting for the end of this tick. */
let queued = false

function write(name: string, value: string | null) {
  const open = get(page).url
  // A write left over from another page does not follow the user to this one.
  const held = next && next.pathname === open.pathname ? next : null
  // What the URL already says needs no navigation: a control bound to a param sets it once as it mounts, and a
  // navigation then would keep the scroll of the page the reader just left.
  if ((held ?? open).searchParams.get(name) === value) return
  next = held ?? new URL(open)
  if (value === null) next.searchParams.delete(name)
  else next.searchParams.set(name, value)
  if (queued) return
  queued = true
  queueMicrotask(async () => {
    queued = false
    const url = next
    if (!url) return
    const href = url.href
    // In place: a filter is not a step to go Back through, and typing must keep its focus and scroll.
    await goto(href, { replaceState: true, keepFocus: true, noScroll: true }).catch(() => {})
    // Unless a later write changed it: that one's navigation is on its way.
    if (next === url && url.href === href) next = null
  })
}

/**
 * A query parameter of the open page as a store. Reading gives the URL's value, or `fallback` when it is absent or not
 * one of `allowed`; setting rewrites the URL in place. The fallback itself is never written, so a default view has a bare URL.
 */
export function queryParam(name: string, fallback: string): Writable<string>
export function queryParam<T extends string>(name: string, fallback: T, allowed: readonly T[]): Writable<T>
export function queryParam<T extends string>(name: string, fallback: T, allowed?: readonly T[]): Writable<T> {
  const read = derived(page, $page => {
    const v = $page.url.searchParams.get(name)
    return v !== null && (!allowed || allowed.includes(v as T)) ? v as T : fallback
  })
  const set = (v: T) => write(name, v === fallback || v === '' ? null : v)
  return { subscribe: read.subscribe, set, update: f => set(f(get(read))) }
}

/**
 * Keep a store and a query parameter the same, for a view whose state lives in a store: the URL wins on load and on Back,
 * and a change of the store is written to the URL. Returns the function that ends it.
 */
export function bindParam<T extends string>(store: Writable<T>, name: string, fallback: T, allowed?: readonly T[]): () => void {
  const param = allowed ? queryParam(name, fallback, allowed) : queryParam(name, fallback) as Writable<T>
  let url = get(param)
  const stopParam = param.subscribe(v => {
    url = v
    if (get(store) !== v) store.set(v)
  })
  const stopStore = store.subscribe(v => {
    if (v !== url) {
      url = v
      param.set(v)
    }
  })
  return () => {
    stopParam()
    stopStore()
  }
}
