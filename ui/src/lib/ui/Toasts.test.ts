// @vitest-environment jsdom
// Where the focus goes when the toast that has it leaves.
import { afterEach, describe, expect, it } from 'vitest'
import { get } from 'svelte/store'
import { mount, settle } from '$lib/testing'
import Toasts from './Toasts.svelte'
import { dismiss, toast, toasts } from './toast'

let target: HTMLElement
let outside: HTMLElement[] = []
let unmount = () => {}

function page() {
  const content = document.createElement('main')
  content.id = 'content'
  content.tabIndex = -1
  const stop = document.createElement('button')
  content.appendChild(stop)
  document.body.appendChild(content)
  outside = [content]
  const made = mount(Toasts, {})
  target = made.target
  unmount = () => made.component.$destroy()
  return { content, stop }
}

afterEach(() => {
  toasts.set([])
  unmount()
  target?.remove()
  outside.forEach(e => e.remove())
})

const undo = () => target.querySelector<HTMLButtonElement>('.undo')!

describe('a toast that goes while it has the focus', () => {
  it('gives the focus back to what had it', async () => {
    const { stop } = page()
    stop.focus()
    const id = toast('Stopped watch/btc', { undo: async () => {} })
    await settle()
    undo().focus()
    await settle()
    // Whatever takes it away: its own undo, its dismiss, or the task moving on.
    dismiss(id)
    await settle()
    expect(get(toasts)).toEqual([])
    expect(document.activeElement).toBe(stop)
  })

  it('gives it to the page when that is gone too, never to nothing', async () => {
    const { content, stop } = page()
    stop.focus()
    toast('Stopped watch/btc', { undo: async () => {} })
    await settle()
    undo().focus()
    await settle()
    stop.remove()
    undo().click()
    await settle()
    expect(document.activeElement).toBe(content)
  })
})
