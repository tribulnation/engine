// @vitest-environment jsdom
// The kill popover of the simulator's Truth page: it only picks which kill, and kills nothing itself.
import { afterEach, describe, expect, it } from 'vitest'
import { get } from 'svelte/store'
import KillMenu from './KillMenu.svelte'
import { taskAction } from '$lib/taskActions'
import { fakeEngine, mount, settle } from '$lib/testing'

const realFetch = globalThis.fetch
afterEach(() => {
  globalThis.fetch = realFetch
  taskAction.set(null)
})

describe('the kill popover', () => {
  it('hands the kill picked to the dialog that asks, as for a stop, and closes', async () => {
    const calls = fakeEngine(() => ({ status: 204 }))
    for (const [label, kind] of [['Kill and restart', 'kill'], ['Kill, stays down', 'killdown']] as const) {
      const { target, component } = mount(KillMenu, { task: 'quote/btc', x: 10, y: 10 })
      let closed = false
      component.$on('close', () => { closed = true })
      await settle()
      ;[...target.querySelectorAll('button')].find(b => b.textContent?.trim() === label)!.click()
      await settle()
      expect(get(taskAction)).toEqual({ kind, key: 'quote/btc' })
      expect(closed).toBe(true)
      component.$destroy()
      target.remove()
    }
    expect(calls).toEqual([])
  })
})
