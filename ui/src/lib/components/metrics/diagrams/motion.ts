// Motion for the diagrams: values glide to their new place, and nothing moves under
// `prefers-reduced-motion`.

import { tweened } from 'svelte/motion'
import { cubicOut } from 'svelte/easing'

export function reducedMotion(): boolean {
  return typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** A number that eases to each new value. */
export function glide(v: number) {
  return tweened(v, { duration: reducedMotion() ? 0 : 700, easing: cubicOut })
}
