// Up and Down through the rows of a list, as in the search box above it: Down from the box enters the list, Up from
// its first row goes back to the box.

/** `use:listKeys` on the list; the box is the page's `[data-find]` input, if it has one, or the one `find` gives. */
export function listKeys(node: HTMLElement, find?: () => HTMLElement | null) {
  const rows = () => [...node.querySelectorAll<HTMLElement>('.row')]
  const box = () => find?.() ?? document.querySelector<HTMLElement>('[data-find]')

  function onKey(e: KeyboardEvent) {
    if ((e.key !== 'ArrowDown' && e.key !== 'ArrowUp') || e.altKey || e.ctrlKey || e.metaKey) return
    const all = rows()
    const at = all.indexOf(document.activeElement as HTMLElement)
    const fromBox = document.activeElement === box() && e.key === 'ArrowDown'
    if (at < 0 && !fromBox) return
    const to = at + (e.key === 'ArrowDown' ? 1 : -1)
    const next = to < 0 ? box() : all[to]
    if (!next) return
    e.preventDefault()
    next.focus()
  }

  document.addEventListener('keydown', onKey)
  return { destroy: () => document.removeEventListener('keydown', onKey) }
}
