import { describe, expect, it } from 'vitest'
import { dependents, editHref, failureText, plan } from './taskActions'
import type { StackState, Task } from './types'

type Row = Pick<Task, 'key' | 'status' | 'targets'>

/** A task, and the keys of the tasks it requires. */
const task = (key: string, status: Task['status'], requires: string[] = []): Row => ({
  key, status, targets: requires.map(k => ({ requirement: 'mid', process: k.split('/')[0], id: k.split('/')[1], key: k })) as Task['targets'],
})

function stack(name: string, status: StackState['status'], keys: string[]): StackState {
  const tasks = keys.map(k => ({ process: k.split('/')[0], id: k.split('/')[1], params: {} }))
  return {
    spec: { name, tasks }, status, reason: null, drift: [],
    live: tasks.map(t => ({ ...t, status: 'running' })),
    updated_at: '2026-12-21T17:20:04Z', applied_at: '2026-12-21T17:20:04Z', applied_by: 'ana',
  } as unknown as StackState
}

const all = [task('mid/sol', 'running'), task('quote/sol', 'running', ['mid/sol']), task('watch/btc', 'running'), task('dca/eth', 'stopped')]
const solPair = stack('sol-pair', 'applied', ['quote/sol', 'spread-watch/sol'])
const stackOf = (...stacks: StackState[]) => (key: string) => stacks.find(s => s.spec.tasks.some(t => `${t.process}/${t.id}` === key)) ?? null
const said = (p: ReturnType<typeof plan>) => p.steps.map(s => `${s.verb} ${s.name}`)

describe('where a task is edited', () => {
  it('is its own form, or its stack\'s on that task\'s column when a stack declares it', () => {
    expect(editHref('watch/btc', null)).toBe('/tasks/watch/btc/edit')
    expect(editHref('quote/sol', 'sol-pair')).toBe('/stacks/sol-pair/edit?task=quote%2Fsol')
  })
})

describe('what an action does', () => {
  it('stops and starts a task nothing depends on at once', () => {
    const lone = stackOf()
    expect(plan('stop', task('watch/btc', 'running'), all, lone)).toMatchObject({ ask: false, steps: [{ verb: 'stop', name: 'watch/btc' }] })
    expect(plan('restart', task('watch/btc', 'running'), all, lone)).toMatchObject({ ask: false, verb: 'Restart', steps: [{ verb: 'restart', name: 'watch/btc' }] })
    expect(plan('restart', task('dca/eth', 'stopped'), all, lone)).toMatchObject({ ask: false, verb: 'Start', steps: [{ verb: 'start', name: 'dca/eth' }] })
  })

  it('stops the tasks that require it first, and shows that before it runs', () => {
    const p = plan('stop', task('mid/sol', 'running'), all, stackOf())
    expect(said(p)).toEqual(['stop quote/sol', 'stop mid/sol'])
    expect([p.ask, p.danger, p.title, p.verb]).toEqual([true, true, 'Stop', 'Stop'])
  })

  it('restarts the tasks that require it with it, and shows that before it runs', () => {
    const p = plan('restart', task('mid/sol', 'running'), all, stackOf())
    expect(said(p)).toEqual(['restart mid/sol', 'restart quote/sol'])
    expect([p.ask, p.title, p.verb]).toEqual([true, 'Restart', 'Restart'])
    // Nothing runs on one that is down: starting it starts it alone.
    expect(said(plan('restart', task('mid/sol', 'stopped'), all, stackOf()))).toEqual(['start mid/sol'])
  })

  it('follows requirements through other tasks, and leaves out what is already down', () => {
    const chain = [task('a/1', 'running'), task('b/1', 'running', ['a/1']), task('c/1', 'running', ['b/1']), task('d/1', 'stopped', ['a/1'])]
    expect(dependents('a/1', chain)).toEqual(['c/1', 'b/1'])
    expect(dependents('c/1', chain)).toEqual([])
  })

  it('detaches the stack of each task it stops', () => {
    expect(said(plan('stop', task('mid/sol', 'running'), all, stackOf(solPair)))).toEqual(['stop quote/sol', 'stop mid/sol', 'detach sol-pair'])
    const own = plan('stop', task('quote/sol', 'running'), all, stackOf(solPair))
    expect(said(own)).toEqual(['stop quote/sol', 'detach sol-pair'])
    expect(own.ask).toBe(true)
  })

  it('does not detach where the stop agrees with the stack: paused, or already detached', () => {
    for (const status of ['paused', 'detached'] as const) {
      const p = plan('stop', task('quote/sol', 'running'), all, stackOf(stack('sol-pair', status, ['quote/sol'])))
      expect([said(p), p.ask]).toEqual([['stop quote/sol'], false])
    }
  })

  it('detaches a paused stack when one of its tasks is started by hand, and only then', () => {
    const paused = stackOf(stack('btc-recorders', 'paused', ['dca/eth']))
    const p = plan('restart', task('dca/eth', 'stopped'), all, paused)
    expect(said(p)).toEqual(['start dca/eth', 'detach btc-recorders'])
    expect([p.ask, p.danger]).toEqual([true, false])
    expect(plan('restart', task('quote/sol', 'running'), all, stackOf(solPair)).ask).toBe(false)
  })

  it('always shows clearing logs and deleting first', () => {
    const lone = plan('fresh', task('dca/eth', 'stopped'), all, stackOf())
    expect(said(lone)).toEqual(['clear dca/eth', 'start dca/eth'])
    expect([lone.ask, lone.title, lone.verb]).toEqual([true, 'Clear the logs of', 'Clear'])
    expect(said(plan('fresh', task('quote/sol', 'running'), all, stackOf(solPair)))).toEqual(['stop quote/sol', 'clear quote/sol', 'start quote/sol', 'detach sol-pair'])
    const gone = plan('delete', task('dca/eth', 'stopped'), all, stackOf(stack('btc-recorders', 'paused', ['dca/eth'])))
    expect([said(gone), gone.ask, gone.verb]).toEqual([['delete dca/eth'], true, 'Delete'])
    expect(said(plan('delete', task('mid/sol', 'running'), all, stackOf(solPair)))).toEqual(['stop quote/sol', 'stop mid/sol', 'delete mid/sol', 'detach sol-pair'])
  })
})

describe('a kill', () => {
  it('is a stop that skips the shutdown: the same steps, always shown first, with a line that says so', () => {
    const down = plan('killdown', task('mid/sol', 'running'), all, stackOf(solPair))
    expect(said(down)).toEqual(['stop quote/sol', 'kill mid/sol', 'detach sol-pair'])
    expect([down.ask, down.danger, down.title, down.verb, down.note]).toEqual([true, true, 'Kill', 'Kill', 'Its shutdown is skipped.'])
    const lone = plan('killdown', task('watch/btc', 'running'), all, stackOf())
    expect([said(lone), lone.ask]).toEqual([['kill watch/btc'], true])
  })

  it('starts the task again where asked, with the tasks that require it, and detaches nothing', () => {
    const again = plan('kill', task('mid/sol', 'running'), all, stackOf(solPair))
    expect(said(again)).toEqual(['kill mid/sol', 'start mid/sol', 'restart quote/sol'])
    expect([again.ask, again.verb]).toEqual([true, 'Kill and restart'])
  })
})

describe('a refusal', () => {
  it('names what to start first when that is why', () => {
    expect(failureText({ kind: 'restart', message: 'quote/btc requires mid/btc.', missing: ['mid/btc'] })).toBe('quote/btc requires mid/btc. Start these first: mid/btc.')
    expect(failureText({ kind: 'stop', message: '500 Internal Server Error', missing: [] })).toBe('500 Internal Server Error')
  })
})
