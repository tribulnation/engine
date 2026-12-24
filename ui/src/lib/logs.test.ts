import { describe, expect, it } from 'vitest'
import type { Attempt, LogEntry, Task } from './types'
import { foldMessage, markHits, matches, outcome, tracebackLabel } from './logs'

let nextId = 1
function line(level: string, msg = 'recorded 4 books', more: Partial<LogEntry> = {}): LogEntry {
  return { id: nextId++, ts: '2026-12-21T17:20:22Z', start: 1, attempt: 1, level, logger: 'sim.processes.BookRecorder', msg, ...more }
}

function attempt(start: number, n: number, more: Partial<Attempt> = {}): Attempt {
  return { start, attempt: n, started_at: '2026-12-21T17:20:00Z', ended_at: '2026-12-21T17:20:07Z', error: null, traceback: null, log_count: 3, ...more }
}

const TRACEBACK = [
  'Traceback (most recent call last):',
  '  File "collector.py", line 41, in run',
  '    history = await self.history()',
  'RuntimeError: funding history is incomplete',
].join('\n')

describe('foldMessage', () => {
  it('shows a short message whole', () => {
    expect(foldMessage('recorded 4 books')).toEqual({ text: 'recorded 4 books', more: null, label: '' })
    expect(foldMessage('a\nb\nc\nd').more).toBeNull()
  })

  it('does not cut a long single line', () => {
    const long = 'x'.repeat(900)
    expect(foldMessage(long)).toEqual({ text: long, more: null, label: '' })
  })

  it('puts a traceback behind a disclosure that says how long it is', () => {
    const f = foldMessage(`run failed\n${TRACEBACK}\n`)
    expect(f.text).toBe('run failed')
    expect(f.more).toBe(TRACEBACK)
    expect(f.label).toBe('Traceback, 4 lines')
  })

  it('leads with the exception when the traceback is all there is', () => {
    expect(foldMessage(TRACEBACK).text).toBe('RuntimeError: funding history is incomplete')
  })

  it('folds the lines after the first of a long message', () => {
    const f = foldMessage('book:\n1\n2\n3\n4\n5')
    expect(f).toEqual({ text: 'book:', more: '1\n2\n3\n4\n5', label: '5 more lines' })
  })

  it('counts one line as one line', () => {
    expect(tracebackLabel('RuntimeError: x')).toBe('Traceback, 1 line')
  })
})

describe('search', () => {
  const e = line('WARNING', 'book 1678 arrived 1148 ms late')

  it('finds a line by its message, its level or its logger, whatever the case', () => {
    expect(matches(e, ' LATE ')).toBe(true)
    expect(matches(e, 'warn')).toBe(true)
    expect(matches(e, 'bookrecorder')).toBe(true)
    expect(matches(e, 'quota')).toBe(false)
    expect(matches(e, '')).toBe(true)
  })

  it('leaves out the lines a -word names: a logger, a level, a text', () => {
    expect(matches(e, '-bookrecorder')).toBe(false)
    expect(matches(e, '-httpx')).toBe(true)
    expect(matches(e, 'late -warn')).toBe(false)
    expect(matches(e, 'late -debug')).toBe(true)
    // A dash inside a word is part of it.
    expect(matches(e, 'book-recorder')).toBe(matches(e, 'book-recorder '))
    expect(markHits('late again', 'late -debug').filter(p => p.hit).map(p => p.text)).toEqual(['late'])
  })

  it('marks every hit and keeps the text whole', () => {
    const parts = markHits('Book 12 of the book', 'book')
    expect(parts).toEqual([
      { text: 'Book', hit: true }, { text: ' 12 of the ', hit: false }, { text: 'book', hit: true },
    ])
    expect(markHits('nothing here', 'book')).toEqual([{ text: 'nothing here', hit: false }])
    expect(markHits('as it is', ' ')).toEqual([{ text: 'as it is', hit: false }])
  })
})

describe('outcome', () => {
  const task = { start: 1, attempt: 2, status: 'running', stop_reason: null } as Task

  it('says how an attempt went', () => {
    expect(outcome(attempt(1, 1, { error: 'boom' }), task)).toEqual({ word: 'Failed', tone: 'bad' })
    expect(outcome(attempt(1, 1), task)).toEqual({ word: 'Ended', tone: 'quiet' })
  })

  it('says what the task says for the attempt that is running now', () => {
    expect(outcome(attempt(1, 2, { ended_at: null }), task).word).toBe('Running')
    expect(outcome(attempt(1, 2, { ended_at: null }), { ...task, status: 'waiting' } as Task).word).not.toBe('Running')
  })
})
