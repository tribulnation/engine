// Whether a press of the mouse or a finger is under way. A cell left by a press says what is wrong with it only once
// the press is over: a line added between the press and its release moves what was pressed away from under it.

import { readable } from 'svelte/store'

export const pressing = readable(false, set => {
  if (typeof window === 'undefined') return
  const down = () => set(true)
  // After the click that the release makes.
  const up = () => setTimeout(() => set(false))
  window.addEventListener('pointerdown', down, true)
  window.addEventListener('pointerup', up, true)
  window.addEventListener('pointercancel', up, true)
  return () => {
    window.removeEventListener('pointerdown', down, true)
    window.removeEventListener('pointerup', up, true)
    window.removeEventListener('pointercancel', up, true)
  }
})
