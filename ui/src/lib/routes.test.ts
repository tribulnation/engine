import { describe, expect, it } from 'vitest'
import { editStackHref, editTaskHref, legacyPath, newStackHref, newTaskHref, pageOf, processHref, stackHref, taskHref, withQuery } from './routes'

describe('page addresses', () => {
  it('puts a task at /tasks/<process>/<id>, with its view state as the query', () => {
    expect(taskHref('funding-collector/doge')).toBe('/tasks/funding-collector/doge')
    expect(taskHref('mid/btc', { tab: 'params', q: 'error' })).toBe('/tasks/mid/btc?tab=params&q=error')
  })

  it('gives each form a page of its own', () => {
    expect(newTaskHref()).toBe('/tasks/new')
    expect(newTaskHref('funding-collector')).toBe('/tasks/new?process=funding-collector')
    expect(editTaskHref('watch/a b')).toBe('/tasks/watch/a%20b/edit')
    expect(newStackHref()).toBe('/stacks/new')
    expect(editStackHref('eth watchers')).toBe('/stacks/eth%20watchers/edit')
  })

  it('escapes what a path cannot hold, so an odd id comes back whole', () => {
    const href = taskHref('watch/a b?c#d%e/f:g.h')
    expect(href).toBe('/tasks/watch/a%20b%3Fc%23d%25e%2Ff%3Ag.h')
    const [, , process, id] = new URL(href, 'http://engine').pathname.split('/')
    expect(`${decodeURIComponent(process)}/${decodeURIComponent(id)}`).toBe('watch/a b?c#d%e/f:g.h')
    expect(stackHref('eth watchers')).toBe('/stacks/eth%20watchers')
    expect(processHref('spread-watch')).toBe('/processes/spread-watch')
  })

  it('leaves empty query values out', () => {
    expect(withQuery('/tasks', { stopped: 1, q: '', group: null, n: undefined })).toBe('/tasks?stopped=1')
    expect(withQuery('/tasks')).toBe('/tasks')
  })

  it('knows which page a path is under, the front page being the task list', () => {
    expect(pageOf('/')).toBe('tasks')
    expect(pageOf('/tasks/new')).toBe('tasks')
    expect(pageOf('/tasks/mid/btc')).toBe('tasks')
    expect(pageOf('/stacks/btc-quote')).toBe('stacks')
    expect(pageOf('/nowhere')).toBeNull()
    expect(pageOf('/constructor')).toBeNull()
  })

  it('sends links from before pages had paths to the page they meant', () => {
    expect(legacyPath('#stacks')).toBe('/stacks')
    expect(legacyPath('#stacks/doge-funding')).toBe('/stacks/doge-funding')
    expect(legacyPath('#stacks/eth%20watchers')).toBe('/stacks/eth%20watchers')
    expect(legacyPath('#metrics')).toBe('/metrics')
    expect(legacyPath('')).toBeNull()
    expect(legacyPath('#section')).toBeNull()
  })
})
