// @vitest-environment jsdom
// Task actions against a fake engine: a plain stop with its undo, the plan before more than the button said
// happens, a second press, and a refusal.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { get } from 'svelte/store'
import { goto } from '$app/navigation'
import TaskActions from './TaskActions.svelte'
import { openTask, setStacks, setTasks } from '$lib/stores'
import { act, taskBusy, taskFailed } from '$lib/taskActions'
import { fakeEngine, mount, settle } from '$lib/testing'
import type { Call, Reply } from '$lib/testing'
import type { StackState, Task } from '$lib/types'
import { dismiss, toasts } from '$lib/ui/toast'

const realFetch = globalThis.fetch

function task(key: string, status: Task['status']): Task {
  const [process, id] = key.split('/')
  return { process, id, key, status, params: { every: 0.25 }, attempt: 1, start: 1, stop_reason: null, error: null, traceback: null, started_at: '2026-12-21T17:20:04Z', stopped_at: null }
}

const btcQuote = {
  spec: { name: 'btc-quote', tasks: [{ process: 'mid', id: 'btc', params: {} }, { process: 'quote', id: 'btc', params: {} }] },
  status: 'applied', reason: null, drift: [],
  live: [{ process: 'mid', id: 'btc', status: 'running', params: {} }, { process: 'quote', id: 'btc', status: 'running', params: {} }],
  updated_at: '2026-12-21T17:20:04Z', applied_at: '2026-12-21T17:20:04Z', applied_by: 'ana',
} as unknown as StackState

let host: TaskActions
let target: HTMLElement
let calls: Call[]
let reply: (c: Call) => Reply
let refreshed: number

const writes = () => calls.filter(c => c.method !== 'GET').map(c => `${c.method} ${c.path}`)
const said = () => get(toasts).map(t => t.message)
const button = (label: string) => [...target.querySelectorAll('button')].find(b => b.textContent?.trim() === label)

beforeEach(() => {
  const quote = { ...task('quote/btc', 'running'), targets: [{ requirement: 'mid', id: 'btc', key: 'mid/btc' }] } as Task
  setTasks([task('watch/btc', 'running'), task('mid/btc', 'running'), quote], [task('dca/eth', 'stopped')])
  setStacks([btcQuote])
  reply = () => ({ status: 204 })
  calls = fakeEngine(c => reply(c))
  refreshed = 0
  const mounted = mount(TaskActions, { refresh: async () => { refreshed++ } })
  host = mounted.component
  target = mounted.target
})

afterEach(() => {
  globalThis.fetch = realFetch
  get(toasts).forEach(t => dismiss(t.id))
  taskFailed.set({})
  openTask(null)
  host.$destroy()
  target.remove()
  vi.mocked(goto).mockClear()
})

describe('task actions', () => {
  const plan = () => [...target.querySelectorAll('.plan li:not(.loose)')].map(li => `${li.querySelector('.verb')?.textContent} ${li.querySelector('.ename')?.textContent}`)
  /** What the plan says happens to a stack, in its own words */
  const loose = () => [...target.querySelectorAll('.plan li.loose')].map(li => li.textContent?.replace(/\s+/g, ' ').trim())

  it('stops a task outside a stack at once, and its toast starts it again', async () => {
    act('stop', 'watch/btc')
    await settle()
    expect(writes()).toEqual(['DELETE /task/watch/btc'])
    expect(calls[0].query).toEqual({ actor: 'ui' })
    expect(refreshed).toBe(1)
    expect(target.querySelector('[role=dialog]')).toBeNull()
    expect(said()).toEqual(['Stopped watch/btc'])
    await get(toasts)[0].undo?.()
    expect(writes()[1]).toBe('POST /task/watch/btc/restart')
    expect(calls[1].body).toEqual({ params: { every: 0.25 } })
  })

  it('takes the offer to undo a stop away once the task is started another way', async () => {
    act('stop', 'watch/btc')
    await settle()
    expect(said()).toEqual(['Stopped watch/btc'])
    act('restart', 'watch/btc')
    await settle()
    expect(said()).toEqual([])
  })

  it('shows what stopping a required task of a stack does, and does it only once confirmed', async () => {
    act('stop', 'mid/btc')
    await settle()
    expect(target.querySelector('h2')?.textContent).toBe('Stop mid/btc')
    expect(plan()).toEqual(['stop quote/btc', 'stop mid/btc'])
    // What the stop means for the stack, in plain words: no "detach".
    expect(loose()).toEqual(['btc-quote will no longer be kept as declared, until you apply it again'])
    expect(writes()).toEqual([])
    // Focus starts on the way out of a stop.
    expect(document.activeElement?.textContent).toBe('Cancel')
    button('Stop')?.click()
    await settle()
    expect(writes()).toEqual(['DELETE /task/mid/btc'])
    expect(said()).toEqual([])
  })

  it('asks before a kill as before a stop, says that the shutdown is skipped, and kills only once confirmed', async () => {
    act('killdown', 'quote/btc')
    await settle()
    expect(target.querySelector('h2')?.textContent).toBe('Kill quote/btc')
    expect(plan()).toEqual(['kill quote/btc'])
    expect(loose()).toEqual(['btc-quote will no longer be kept as declared, until you apply it again'])
    expect(target.querySelector('.note')?.textContent).toBe('Its shutdown is skipped.')
    expect(writes()).toEqual([])
    expect(document.activeElement?.textContent).toBe('Cancel')
    button('Kill')?.click()
    await settle()
    expect(writes()).toEqual(['POST /sim/tasks/quote/btc/kill'])
    expect(calls.find(c => c.method === 'POST')?.body).toEqual({ restart: false })
  })

  it('asks before a kill that starts the task again too, and detaches nothing with it', async () => {
    act('kill', 'watch/btc')
    await settle()
    expect(plan()).toEqual(['kill watch/btc', 'start watch/btc'])
    expect(loose()).toEqual([])
    expect(writes()).toEqual([])
    button('Kill and restart')?.click()
    await settle()
    expect(calls.filter(c => c.method === 'POST').map(c => [c.path, c.body])).toEqual([['/sim/tasks/watch/btc/kill', { restart: true }]])
  })

  it('changes nothing when backed out of', async () => {
    act('stop', 'quote/btc')
    await settle()
    button('Cancel')?.click()
    await settle()
    expect(writes()).toEqual([])
    // The same task takes a new action afterwards.
    act('stop', 'watch/btc')
    await settle()
    expect(writes()).toEqual(['DELETE /task/watch/btc'])
  })

  it('takes one write a task at a time: a second press does nothing', async () => {
    let answer: () => void = () => {}
    const realFake = globalThis.fetch
    globalThis.fetch = (async (...args: Parameters<typeof fetch>) => {
      if (args[1]?.method === 'DELETE') await new Promise<void>(r => { answer = r })
      return realFake(...args)
    }) as typeof fetch
    act('stop', 'watch/btc')
    await settle()
    expect(get(taskBusy)).toEqual({ 'watch/btc': 'stop' })
    act('stop', 'watch/btc')
    act('restart', 'watch/btc')
    await settle()
    answer()
    await settle()
    expect(writes()).toEqual(['DELETE /task/watch/btc'])
    expect(get(taskBusy)).toEqual({})
  })

  it('keeps the plan open with the engine\'s refusal, said there and nowhere else', async () => {
    reply = () => ({ status: 409, json: { detail: 'The engine is shutting down.' } })
    act('delete', 'dca/eth')
    await settle()
    expect(plan()).toEqual(['delete dca/eth'])
    button('Delete')?.click()
    await settle()
    expect(target.querySelector('[role=alert]')?.textContent).toBe('The engine is shutting down.')
    // The dialog says it: the page behind does not say it a second time.
    expect(get(taskFailed)['dca/eth']).toBeUndefined()
    expect(get(taskBusy)).toEqual({})
  })

  it('reports a refused start in a toast, with what to start first', async () => {
    reply = () => ({ status: 409, json: { detail: { message: 'dca/eth requires mid/eth.', missing: ['mid/eth'] } } })
    act('restart', 'dca/eth')
    await settle()
    expect(said()).toEqual(['Could not start dca/eth: dca/eth requires mid/eth. Start these first: mid/eth.'])
    expect(get(taskFailed)['dca/eth'].kind).toBe('restart')
  })

  it('clears the logs, then starts the task again', async () => {
    act('fresh', 'dca/eth')
    await settle()
    expect(target.querySelector('h2')?.textContent).toBe('Clear the logs of dca/eth')
    expect(plan()).toEqual(['clear dca/eth', 'start dca/eth'])
    button('Clear')?.click()
    await settle()
    expect(writes()).toEqual(['DELETE /task/dca/eth', 'DELETE /task/dca/eth/logs', 'POST /task/dca/eth/restart'])
  })

  it('deletes a task from its own page and goes back to the list', async () => {
    openTask('dca/eth')
    act('delete', 'dca/eth')
    await settle()
    button('Delete')?.click()
    await settle()
    expect(calls.find(c => c.method === 'DELETE')?.query).toEqual({ actor: 'ui', purge: 'true' })
    expect(goto).toHaveBeenCalledWith('/tasks')
    expect(said()).toEqual(['Deleted dca/eth'])
  })
})
