// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'
import StartTaskModal from './StartTaskModal.svelte'
import { openModal, openModifyModal, processes, showModal } from '$lib/stores'
import { fakeEngine, settle } from '$lib/testing'
import type { Call } from '$lib/testing'
import type { Process, ProcessSchema } from '$lib/types'
import hedgerSchema from '$lib/fixtures/hedger-schema.json'

const restart = { on: 'error', delay: 1, max_attempts: 5, limit: null, backoff: 1, max_delay: null }
const proc = (name: string, schema: unknown) => ({ name, description: null, schema: schema as ProcessSchema, restart, requirements: [] }) as unknown as Process
const hedger = proc('hedger', hedgerSchema)
const feed = proc('book-feed', { type: 'object', properties: { depth: { type: 'integer', default: 10, title: 'Depth' } } })

let target: HTMLElement
let calls: Call[]

function mount() {
  calls = fakeEngine(() => ({ json: {} }))
  processes.set([hedger, feed])
  target = document.createElement('div')
  document.body.appendChild(target)
  new StartTaskModal({ target, context: new Map([['refresh', async () => {}]]) })
}

afterEach(() => {
  showModal.set(false)
  target?.remove()
})

/** The ids of the param inputs in sight: outside the expander, or in it once open. */
function shown(): string[] {
  return [...target.querySelectorAll<HTMLElement>('.params > .field')]
    .filter(f => !f.closest('details') || f.closest('details')!.open)
    .map(f => f.querySelector('[id^="field-"]')!.id.slice(6))
}

function type(id: string, value: string) {
  const el = target.querySelector<HTMLInputElement>(`#${id}`)!
  el.value = value
  el.dispatchEvent(new Event('input', { bubbles: true }))
}

describe('StartTaskModal', () => {
  it('picks the process with chips, and shows what must be filled in, the defaults behind one expander', async () => {
    mount()
    openModal()
    await settle()
    expect(target.querySelector('select')).toBeNull()
    const chips = [...target.querySelectorAll<HTMLButtonElement>('.procs [role="radio"]')]
    expect(chips.map(c => c.textContent)).toEqual(['Hedger', 'Book feed'])
    // The id stays on hover.
    expect(chips.map(c => c.title)).toEqual(['hedger', 'book-feed'])
    chips[0].click()
    await settle()
    expect(chips[0].getAttribute('aria-checked')).toBe('true')
    expect(shown()).toEqual(['listen', 'hedges'])
    const more = target.querySelector<HTMLDetailsElement>('details.more')!
    expect(more.open).toBe(false)
    expect(more.querySelector('summary')!.textContent).toBe('12 optional settings · defaults')
    // An empty group says what it is for from the start; an input's description waits for its turn.
    expect(target.querySelector('#field-listen')!.closest('.field')!.querySelector('.fl-about')!.textContent).toContain('Markets whose fills are hedged')
    expect(target.querySelector('.fl-help')!.getAttribute('aria-expanded')).toBe('true')
    expect(target.querySelector('.field:not(.group) .fl-about')).toBeNull()
    // A long one (the hedges') stays behind its "?".
    expect(target.querySelector('#field-hedges')!.closest('.field')!.querySelector('.fl-about')).toBeNull()
    expect(target.querySelector('.ml-add')!.textContent).toBe('+ Add market')
    expect(target.querySelector('.restart')!.textContent).toMatch(/^(Restarts|Never|Always)/)
    // No type chips, no "default …" in the labels.
    expect(target.querySelector('.params .chip')).toBeNull()
    expect(target.querySelector('.params')!.textContent).not.toContain('default')
  })

  it('sends every param as before, the folded defaults included', async () => {
    mount()
    openModal('book-feed')
    await settle()
    expect(shown()).toEqual([])
    expect(target.querySelector('details.more summary')!.textContent).toBe('1 optional setting · defaults')
    type('run-id', 'btc')
    target.querySelector<HTMLButtonElement>('.modal-foot .btn.primary')!.click()
    await settle()
    const start = calls.find(c => c.method === 'POST')!
    expect(start.body).toMatchObject({ params: { depth: 10 } })
  })

  it('shows the params a task changed when modifying it', async () => {
    mount()
    openModifyModal('hedger', 'btc', { listen: [], hedges: [], slippage: '0.002', rounds: 2 })
    await settle()
    // rounds is at its default (2): folded.
    expect(shown()).toEqual(['listen', 'hedges', 'slippage'])
    expect(target.querySelector('details.more summary')!.textContent).toBe('11 optional settings · defaults')
  })
})
