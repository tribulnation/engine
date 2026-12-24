import { describe, expect, it } from 'vitest'
import type { Task, TaskStatus } from '$lib/types'
import { parts, searchTasks, stopWord } from './list'

function task(key: string, status: TaskStatus = 'running', more: Partial<Task> = {}): Task {
  const [process, id] = key.split('/')
  return {
    process, id, key, status, params: {}, attempt: 1, start: 1, stop_reason: null, error: null, traceback: null,
    started_at: '2026-12-21T17:20:00Z', stopped_at: null, ...more,
  }
}

const tasks = [
  task('mid/btc'), task('quote/btc', 'starting'), task('spread-watch/doge'), task('watch/sol', 'waiting'), task('dca/btc-weekly'),
  task('funding-collector/eth', 'error', { stopped_at: '2026-12-21T17:20:26Z' }),
  task('funding-collector/doge', 'error', { stopped_at: '2026-12-21T17:20:29Z' }),
  task('spread-watch/eth-kraken', 'stopped'), task('dca/eth', 'stopped'),
]
const keys = (all: Task[]) => all.map(t => t.key)

describe('the task list', () => {
  it('puts what failed on top, newest failure first, then what is up by name, then the stopped', () => {
    const list = parts(tasks)
    expect(keys(list.failed)).toEqual(['funding-collector/doge', 'funding-collector/eth'])
    expect(keys(list.live)).toEqual(['dca/btc-weekly', 'mid/btc', 'quote/btc', 'spread-watch/doge', 'watch/sol'])
    expect(keys(list.stopped)).toEqual(['dca/eth', 'spread-watch/eth-kraken'])
  })

  it('finds every word of a search, in any order, in what a row says', () => {
    const text = (t: Task) => `${t.key} ${t.status === 'error' ? 'Failed' : ''} ${t.key.endsWith('doge') ? 'doge-funding' : ''}`
    expect(keys(searchTasks(tasks, 'DOGE failed', text))).toEqual(['funding-collector/doge'])
    expect(keys(searchTasks(tasks, 'funding', text))).toEqual(['spread-watch/doge', 'funding-collector/eth', 'funding-collector/doge'])
    expect(searchTasks(tasks, '  ', text)).toBe(tasks)
    expect(searchTasks(tasks, 'nothing-like-it', text)).toEqual([])
  })

  it('says how a task stopped in one word', () => {
    expect(stopWord('Paused with its stack')).toBe('paused')
    expect(stopWord('Ended on its own')).toBe('ended')
    expect(stopWord('Stopped by cli')).toBe('stopped')
  })
})
