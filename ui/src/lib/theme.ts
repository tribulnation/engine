// Colour mode: dark, unless light or the system's was picked (remembered per browser). `data-mode` on <html> picks
// the tokens.

import { derived, writable } from 'svelte/store'

export type Mode = 'dark' | 'light'
export type Theme = 'system' | Mode

const KEY = 'engine-theme'

function read(): Theme {
  try {
    const v = localStorage.getItem(KEY)
    return v === 'light' || v === 'system' ? v : 'dark'
  } catch {
    return 'dark'
  }
}

const query = typeof matchMedia === 'function' ? matchMedia('(prefers-color-scheme: light)') : null

/** What was picked. */
export const theme = writable<Theme>(typeof window === 'undefined' ? 'dark' : read())
/** Whether the system asks for light. */
const systemLight = writable(query?.matches ?? false)
query?.addEventListener?.('change', e => systemLight.set(e.matches))

/** The mode on screen. */
export const mode = derived([theme, systemLight], ([$theme, $light]): Mode => $theme === 'system' ? ($light ? 'light' : 'dark') : $theme)

mode.subscribe(m => {
  if (typeof document !== 'undefined') document.documentElement.dataset.mode = m
})

theme.subscribe(t => {
  try {
    if (t === 'dark') localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, t)
  } catch { /* storage unavailable */ }
})

const NEXT: Record<Theme, Theme> = { dark: 'light', light: 'system', system: 'dark' }

/** The next choice: dark, light, system. */
export function cycleTheme() {
  theme.update(t => NEXT[t])
}
