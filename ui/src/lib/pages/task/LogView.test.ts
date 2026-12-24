// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'
import LogView from './LogView.svelte'
import { attempts, logs } from '$lib/stores'
import { fakeEngine, mount, settle } from '$lib/testing'
import type { Call } from '$lib/testing'
import type { Attempt, LogEntry } from '$lib/types'

const TRACEBACK = 'Traceback (most recent call last):\n  File "collector.py", line 41, in run\nRuntimeError: funding history is incomplete'

function line(id: number, level: string, msg: string, more: Partial<LogEntry> = {}): LogEntry {
  return { id, ts: `2026-12-21T17:20:${String(id).padStart(2, '0')}Z`, start: 1, attempt: 1, level, logger: 'sim.processes.BookRecorder', msg, ...more }
}

const STORED = [
  line(1, 'INFO', 'start book-recorder/btc by cli', { attempt: 0, logger: 'tribulnation.engine.runtime' }),
  line(2, 'INFO', 'recorded 4 books'),
  line(3, 'WARNING', 'book 5 arrived late'),
  line(4, 'ERROR', `run failed\n${TRACEBACK}`, { logger: 'tribulnation.engine.runtime' }),
  line(5, 'INFO', 'recorded 8 books', { attempt: 2 }),
]
const attempt = (n: number, more: Partial<Attempt> = {}): Attempt =>
  ({ start: 1, attempt: n, started_at: '2026-12-21T17:20:00Z', ended_at: '2026-12-21T17:20:04Z', error: null, traceback: null, log_count: 3, ...more })

let target: HTMLElement
let calls: Call[]
let stored = STORED

async function show(props: { q?: string, live?: boolean } = {}, record = [attempt(2, { ended_at: null, log_count: 1 }), attempt(1, { error: 'RuntimeError: funding history is incomplete' })]) {
  // The engine's `/logs`: the newest lines of the task, or of one run when asked for one.
  calls = fakeEngine(c => ({ json: c.query.attempt ? STORED.filter(e => String(e.attempt) === c.query.attempt) : stored }))
  attempts.set(record)
  const made = mount(LogView, { key: 'book-recorder/btc', q: '', live: false, mark: '1.2:running', ...props })
  target = made.target
  await settle()
  return made.component
}

const texts = () => [...target.querySelectorAll('.line .text')].map(e => e.textContent)
const heads = () => [...target.querySelectorAll<HTMLButtonElement>('.run')]
const logCalls = () => calls.filter(c => c.path.endsWith('/logs'))

afterEach(() => {
  target?.remove()
  logs.set([])
  attempts.set([])
  stored = STORED
})

describe('LogView', () => {
  it('opens on the newest run, newest line first, with the earlier runs closed under their headings', async () => {
    await show()
    expect(heads().map(h => [h.querySelector('.n')?.textContent, h.getAttribute('aria-expanded')])).toEqual([['Run 2', 'true'], ['Run 1', 'false']])
    expect(texts()).toEqual(['recorded 8 books'])
    // The run that failed says so on its heading.
    expect(heads()[1].querySelector('.bad')?.textContent).toBe('failed')
    expect(heads()[0].querySelector('.bad')).toBeNull()
  })

  it('opens an earlier run on its heading, with the lines the first request already brought', async () => {
    await show()
    heads()[1].click()
    await settle()
    expect(texts()).toEqual(['recorded 8 books', 'run failed', 'book 5 arrived late', 'recorded 4 books', 'start book-recorder/btc by cli'])
    expect(logCalls().length).toBe(1)
    heads()[0].click()
    await settle()
    expect(texts()).toEqual(['run failed', 'book 5 arrived late', 'recorded 4 books', 'start book-recorder/btc by cli'])
  })

  it('fetches the lines of a run that were not loaded when it is opened', async () => {
    stored = STORED.filter(e => e.attempt === 2)
    await show()
    expect(texts()).toEqual(['recorded 8 books'])
    heads()[1].click()
    await settle()
    expect(logCalls().at(-1)?.query).toEqual({ start: '1', attempt: '1' })
    expect(texts()).toEqual(['recorded 8 books', 'run failed', 'book 5 arrived late', 'recorded 4 books'])
  })

  it('shows one run without a heading', async () => {
    stored = STORED.filter(e => e.attempt !== 2)
    await show({}, [attempt(1)])
    expect(heads()).toEqual([])
    expect(texts().length).toBe(4)
  })

  it('names a level only when it is not plain info, and keeps a traceback behind a disclosure', async () => {
    await show({ q: 'book' })
    expect([...target.querySelectorAll('.line .lv')].map(e => e.textContent)).toEqual(['', 'WARN', '', ''])
    await show({ q: 'run failed' })
    const details = target.querySelector<HTMLDetailsElement>('.line details')!
    expect(details.open).toBe(false)
    expect(details.querySelector('summary .sr-only')!.textContent).toBe('Traceback, 3 lines')
    expect(details.querySelector('pre')!.textContent).toBe(TRACEBACK)
  })

  it('filters by text, by level and by logger across every run, and marks the hits', async () => {
    await show({ q: 'recorded' })
    expect(texts()).toEqual(['recorded 8 books', 'recorded 4 books'])
    expect([...target.querySelectorAll('mark')].map(m => m.textContent)).toEqual(['recorded', 'recorded'])
    // Under a filter every run that has a hit shows, and none can be closed.
    expect(heads().every(h => h.disabled)).toBe(true)
    await show({ q: 'warning' })
    expect(texts()).toEqual(['book 5 arrived late'])
    expect(heads().length).toBe(1)
    await show({ q: 'engine.runtime' })
    expect(texts()).toEqual(['run failed', 'start book-recorder/btc by cli'])
  })

  it('says so when nothing matches, and clears the filter', async () => {
    await show({ q: 'nothing-like-it' })
    expect(target.querySelector('.none')?.textContent).toContain('No loaded line matches “nothing-like-it”')
    target.querySelector<HTMLButtonElement>('.none button')!.click()
    await settle()
    expect(target.querySelector('.none')).toBeNull()
    expect(texts()).toEqual(['recorded 8 books'])
  })

  it('offers the older lines when nothing loaded matches and the engine holds more, until there are none', async () => {
    await show({ q: 'nothing-like-it' }, [attempt(2, { ended_at: null, log_count: 40 }), attempt(1)])
    expect(target.querySelector('.none')?.textContent).toContain('No loaded line matches “nothing-like-it”')
    const older = target.querySelector<HTMLButtonElement>('.older')!
    expect(older.textContent).toBe('Older lines')
    older.click()
    await settle()
    expect(logCalls().at(-1)?.query).toMatchObject({ attempt: '2', before: '5' })
    // The page came back short: every line is loaded, and "no loaded line" is now all there is to say.
    expect(target.querySelector('.older')).toBeNull()
  })

  it('says a task wrote nothing, and that the log failed to load', async () => {
    stored = []
    await show({}, [])
    expect(target.querySelector('.none')?.textContent?.trim()).toBe('No log lines.')
    target.remove()
    calls = fakeEngine(() => ({ status: 500, json: { detail: 'The store is locked.' } }))
    target = mount(LogView, { key: 'book-recorder/btc', q: '', live: false, mark: 'x' }).target
    await settle()
    expect(target.querySelector('[role=alert]')?.textContent).toContain('Could not load the log')
    expect(target.querySelector('[role=alert]')?.textContent).toContain('The store is locked.')
  })

  it('shows a line that arrives live at the top of its run', async () => {
    await show({ live: true })
    logs.update(all => [...all, line(0, 'INFO', 'recorded 12 books', { attempt: 2, ts: '2026-12-21T17:20:09Z' })])
    await settle()
    expect(texts()).toEqual(['recorded 12 books', 'recorded 8 books'])
  })

  it('offers the older lines of a run the engine still holds, and fetches the page before the oldest shown', async () => {
    await show({}, [attempt(2, { ended_at: null, log_count: 40 }), attempt(1)])
    const older = target.querySelector<HTMLButtonElement>('.older')!
    expect(older.textContent).toBe('Older lines')
    older.click()
    await settle()
    expect(logCalls().at(-1)?.query).toEqual({ start: '1', attempt: '2', before: '5' })
    // The page came back short: there is nothing older to offer.
    expect(target.querySelector('.older')).toBeNull()
  })
})
