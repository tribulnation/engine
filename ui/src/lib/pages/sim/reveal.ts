/** Bring a message that just appeared into view: in a dialog whose form scrolls, an error under the fold would go unseen. */
export function reveal(node: HTMLElement) {
  node.scrollIntoView({ block: 'nearest' })
}
