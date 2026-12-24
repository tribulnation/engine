import { afterEach, describe, expect, it } from 'vitest'
import * as api from './api'
import { ApiError, engineFault, NO_ANSWER, plainIssue } from './api'
import { fakeEngine } from './testing'
import type { Plan } from './types'
import fixture from './fixtures/stacks.json'

const realFetch = globalThis.fetch
afterEach(() => { globalThis.fetch = realFetch })

describe('stack requests', () => {
  it('plans a PUT without confirm and applies with it', async () => {
    const calls = fakeEngine(() => ({ json: { plan: fixture.blocked } }))
    const req = { tasks: [], owner: 'desk', labels: { coin: 'epsilon' }, description: null }
    await api.putStack('epsilon basis', req)
    await api.putStack('epsilon basis', req, 'tok')
    expect(calls[0]).toEqual({ method: 'PUT', path: '/stacks/epsilon%20basis', query: { actor: 'ui' }, body: req })
    expect(calls[1].query).toEqual({ actor: 'ui', confirm: 'tok' })
  })

  it('resumes, removes and releases without a body', async () => {
    const calls = fakeEngine(() => ({ json: { plan: fixture.resume } }))
    await api.resumeStack('demo-sigma', 'tok')
    await api.deleteStack('demo-sigma', { release: false })
    await api.deleteStack('demo-sigma', { release: true, confirm: 'tok' })
    expect(calls[0]).toEqual({ method: 'POST', path: '/stacks/demo-sigma/resume', query: { actor: 'ui', confirm: 'tok' }, body: undefined })
    expect(calls[1]).toEqual({ method: 'DELETE', path: '/stacks/demo-sigma', query: { actor: 'ui', release: 'false' }, body: undefined })
    expect(calls[2].query).toEqual({ actor: 'ui', release: 'true', confirm: 'tok' })
  })

  it('plans a pause without confirm and pauses with it', async () => {
    const calls = fakeEngine(() => ({ json: { plan: fixture.pause } }))
    await api.pauseStack('demo-alpha')
    await api.pauseStack('demo-alpha', 'tok')
    expect(calls[0]).toEqual({ method: 'POST', path: '/stacks/demo-alpha/pause', query: { actor: 'ui' }, body: undefined })
    expect(calls[1]).toEqual({ method: 'POST', path: '/stacks/demo-alpha/pause', query: { actor: 'ui', confirm: 'tok' }, body: undefined })
  })

  it('reads audit entries an older engine stored, with findings and no errors or warnings', async () => {
    const { errors: _e, warnings: _w, ...rest } = fixture.resume
    const old = { ...rest, findings: [], overrides: [] }
    fakeEngine(() => ({ json: [{ stack: 'demo-sigma', ts: '2026-12-01T00:00:00Z', actor: 'ui', action: 'apply', plan: old, result: null, note: null }] }))
    const [entry] = await api.fetchStackAudit('demo-sigma')
    expect(entry.plan?.errors).toEqual([])
    expect(entry.plan?.warnings).toEqual([])
  })

  it('reads the new plan out of a 409 answer to a confirm', async () => {
    fakeEngine(() => ({ status: fixture.changed.status, json: { detail: fixture.changed.detail } }))
    const e = await api.resumeStack('demo-epsilon', 'old').catch(e => e)
    expect(e).toBeInstanceOf(ApiError)
    expect(e.status).toBe(409)
    expect(e.message).toBe('the plan changed since it was confirmed')
    expect(e.plan.reason).toBe('changed')
    expect((e.plan.plan as Plan).token).toBe(fixture.changed.detail.plan.token)
  })

  it('has no plan on other errors', async () => {
    fakeEngine(() => ({ status: 404, json: { detail: 'no stack named x' } }))
    const e = await api.fetchStack('x').catch(e => e)
    expect(e.status).toBe(404)
    expect(e.plan).toBeNull()
  })
})

describe('what a failed request says', () => {
  it('drops the prefix pydantic puts before a validator\'s own words, in a refusal and in each issue of one', async () => {
    expect(plainIssue('Value error, sell needs a floor')).toBe('sell needs a floor')
    expect(plainIssue('Assertion error, qty must be positive')).toBe('qty must be positive')
    expect(plainIssue('Field required')).toBe('Field required')
    // Never down to nothing.
    expect(plainIssue('Value error, ')).toBe('Value error, ')
    fakeEngine(() => ({ status: 422, json: { detail: [{ loc: ['params', 'qty'], msg: 'Value error, qty must be positive' }] } }))
    expect((await api.fetchStack('x').catch(e => e)).message).toBe('params.qty: qty must be positive')
    fakeEngine(() => ({ status: 400, json: { detail: 'Value error, no such market' } }))
    expect((await api.fetchStack('x').catch(e => e)).message).toBe('no such market')
  })

  it('tells an engine that answers with an error from one that does not answer', async () => {
    fakeEngine(() => ({ status: 500, json: { detail: 'boom' } }))
    expect(await api.fetchHealth()).toEqual({ status: 'offline', fault: '500: boom' })
    // Nothing in the answer, or a gateway's status: nothing came from the engine itself.
    fakeEngine(() => ({ status: 500 }))
    expect(await api.fetchHealth()).toEqual({ status: 'offline', fault: undefined })
    fakeEngine(() => ({ status: 502, json: { detail: 'bad gateway' } }))
    expect(await api.fetchHealth()).toEqual({ status: 'offline', fault: undefined })
    globalThis.fetch = (async () => { throw new TypeError('Failed to fetch') }) as typeof fetch
    const e = await api.fetchTasks().catch(e => e)
    expect(e.message).toBe(NO_ANSWER)
    expect(engineFault(e)).toBe('')
    expect(await api.fetchHealth()).toEqual({ status: 'offline', fault: undefined })
  })
})
