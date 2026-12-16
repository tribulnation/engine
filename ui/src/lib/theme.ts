// Colour theme: follow the OS, or force light or dark (remembered per browser).

import { writable } from 'svelte/store'

export type Theme = 'system' | 'light' | 'dark'

const KEY = 'engine-theme'

function read(): Theme {
  try {
    const v = localStorage.getItem(KEY)
    return v === 'light' || v === 'dark' ? v : 'system'
  } catch {
    return 'system'
  }
}

export const theme = writable<Theme>(typeof window === 'undefined' ? 'system' : read())

theme.subscribe(t => {
  if (typeof document === 'undefined') return
  if (t === 'system') delete document.documentElement.dataset.theme
  else document.documentElement.dataset.theme = t
  try {
    if (t === 'system') localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, t)
  } catch { /* storage unavailable */ }
})

const NEXT: Record<Theme, Theme> = { system: 'light', light: 'dark', dark: 'system' }

export function cycleTheme() {
  theme.update(t => NEXT[t])
}
