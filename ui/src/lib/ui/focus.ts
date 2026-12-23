// Keyboard focus for overlays: kept inside while one is open, given back when it closes.

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
const FIELD = 'input:not([disabled]):not([type="hidden"]), textarea:not([disabled])'

function focusable(node: HTMLElement): HTMLElement[] {
  return [...node.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(e => e.offsetParent !== null || e === document.activeElement)
}

/** A touch screen, where focusing a field opens the keyboard over the page. */
export function touchScreen(): boolean {
  return typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches
}

/** Each open overlay, with what had the focus before it opened. */
const origins = new Map<HTMLElement, HTMLElement | null>()

/**
 * `use:trapFocus` on a dialog, sheet or menu: focuses the element marked `data-autofocus`, else the first field to
 * fill in (not on a touch screen, where that would open the keyboard), else the first control; keeps Tab inside, and on close gives focus back to what had it. An overlay opened
 * from inside another that has closed meanwhile (the search, from the More sheet) gives it back to what opened that one.
 */
export function trapFocus(node: HTMLElement) {
  const before = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const outer = [...origins.keys()].find(o => o.contains(before))
  const origin = outer ? origins.get(outer) ?? null : null
  origins.set(node, before)
  // On a touch screen a focused field brings the keyboard up over half the sheet: only a field that asks for it gets it.
  const touch = touchScreen()
  const control = focusable(node)[0]
  const first = node.querySelector<HTMLElement>('[data-autofocus]')
    ?? (touch ? (control?.matches(FIELD) ? null : control) : node.querySelector<HTMLElement>(FIELD) ?? control)
    ?? node
  first.focus({ preventScroll: true })

  function onKey(e: KeyboardEvent) {
    if (e.key !== 'Tab') return
    const all = focusable(node)
    if (all.length === 0) return e.preventDefault()
    const [head, tail] = [all[0], all[all.length - 1]]
    const at = document.activeElement
    if (e.shiftKey && (at === head || !node.contains(at))) {
      e.preventDefault()
      tail.focus()
    } else if (!e.shiftKey && (at === tail || !node.contains(at))) {
      e.preventDefault()
      head.focus()
    }
  }
  node.addEventListener('keydown', onKey)

  return {
    destroy() {
      node.removeEventListener('keydown', onKey)
      origins.delete(node)
      // Unless something else took the focus meanwhile (an overlay opened from this one).
      const at = document.activeElement
      const free = !at || at === document.body || node.contains(at)
      const back = before?.isConnected ? before : origin
      if (free && back?.isConnected) back.focus({ preventScroll: true })
    },
  }
}

let locks = 0

/** `use:lockScroll` on an overlay: the page behind does not scroll while it is open. */
export function lockScroll(_: HTMLElement) {
  if (locks++ === 0) document.documentElement.style.overflow = 'hidden'
  return {
    destroy() {
      if (--locks === 0) document.documentElement.style.overflow = ''
    },
  }
}
