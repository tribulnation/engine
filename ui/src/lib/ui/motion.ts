// Motion primitives. The rules are in styles/motion.css; the durations here are the `--t-*` tokens.
// Every one of them does nothing under prefers-reduced-motion.

import { tick } from 'svelte'
import { flip } from 'svelte/animate'
import type { AnimationConfig, FlipParams } from 'svelte/animate'
import { cubicIn, cubicOut } from 'svelte/easing'
import type { TransitionConfig } from 'svelte/transition'

/** Milliseconds, as the `--t-*` tokens of styles/tokens.css. */
export const T = { fast: 100, enter: 160, exit: 110, sheet: 200, sheetExit: 140, move: 180, flash: 900 } as const

export function reducedMotion(): boolean {
  return typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** Phone width: where dialogs and menus come up from the bottom. */
export function phone(): boolean {
  return typeof matchMedia === 'function' && matchMedia('(max-width: 768px)').matches
}

function ms(duration: number): number {
  return reducedMotion() ? 0 : duration
}

/** A scrim appearing. */
export function fadeIn(_: Element): TransitionConfig {
  return { duration: ms(T.enter), easing: cubicOut, css: t => `opacity: ${t}` }
}

export function fadeOut(_: Element): TransitionConfig {
  return { duration: ms(T.exit), easing: cubicIn, css: t => `opacity: ${t}` }
}

/** A menu or dialog appearing: fades in while settling a few pixels (`y` < 0 comes from above). On a phone a dialog rises as a sheet. */
export function popIn(_: Element, { y = -6, sheet = false }: { y?: number, sheet?: boolean } = {}): TransitionConfig {
  if (sheet && phone()) return riseIn(_)
  return { duration: ms(T.enter), easing: cubicOut, css: t => `opacity: ${t}; transform: translateY(${(1 - t) * y}px)` }
}

/** The matching exit: shorter, and it barely moves. */
export function popOut(_: Element, { y = -6, sheet = false }: { y?: number, sheet?: boolean } = {}): TransitionConfig {
  if (sheet && phone()) return riseOut(_)
  return { duration: ms(T.exit), easing: cubicIn, css: t => `opacity: ${t}; transform: translateY(${(1 - t) * y / 2}px)` }
}

/** A sheet coming up from the bottom edge. */
export function riseIn(_: Element): TransitionConfig {
  return { duration: ms(T.sheet), easing: cubicOut, css: t => `transform: translateY(${(1 - t) * 100}%)` }
}

export function riseOut(_: Element): TransitionConfig {
  return { duration: ms(T.sheetExit), easing: cubicIn, css: t => `transform: translateY(${(1 - t) * 100}%)` }
}

/** Until this moment (performance.now()) rows are laid out where they belong, not moved there. */
let stillUntil = 0

/**
 * Called when data lands for the first time (the tasks, the stacks, the history, the metrics) and when the page changes:
 * the rows this re-sorts take their place at once. Only what changes on a page that was already complete moves.
 */
export function holdStill(forMs = 120) {
  if (typeof performance !== 'undefined') stillUntil = Math.max(stillUntil, performance.now() + forMs)
}

/**
 * A row that changes place settles there instead of jumping: `animate:settle` on the element of a keyed `{#each}`.
 * Rows that stay put do not move, so a poll that changes nothing animates nothing; nor does the first data of a page (`holdStill`).
 */
export function settle(node: Element, fromTo: { from: DOMRect, to: DOMRect }, params: FlipParams = {}): AnimationConfig {
  const still = typeof performance !== 'undefined' && performance.now() < stillUntil
  return flip(node, fromTo, { duration: still ? 0 : ms(T.move), easing: cubicOut, ...params })
}

/**
 * Which rows of a keyed list may settle: only in the update in which the list's own order or membership changed. When
 * the page above it grows or shrinks (a callout, another table's row) the rows go with the page instead of gliding after it.
 * `const moves = listMoves()`, `$: moves.see(rows.map(r => r.key))`, `animate:settle={moves.params}`.
 */
export function listMoves() {
  let last: string | null = null
  let own = false
  return {
    see(keys: string[]) {
      const now = keys.join('\n')
      if (last !== null && now !== last) {
        own = true
        void tick().then(() => { own = false })
      }
      last = now
    },
    get params(): FlipParams {
      return own ? {} : { duration: 0 }
    },
    /** True in the update in which the list itself changed */
    get own() {
      return own
    },
  }
}

/**
 * A live value that changed is highlighted once: `use:flash={value}`. Nothing happens on first paint, nor when an
 * update brings the same value.
 */
export function flash(node: HTMLElement, value: unknown) {
  let timer: ReturnType<typeof setTimeout> | undefined
  return {
    update(next: unknown) {
      if (next === value) return
      value = next
      node.classList.remove('value-changed')
      void node.offsetWidth
      node.classList.add('value-changed')
      clearTimeout(timer)
      timer = setTimeout(() => node.classList.remove('value-changed'), T.flash)
    },
    destroy() {
      clearTimeout(timer)
    },
  }
}
