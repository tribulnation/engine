import type {
  Attempt, AuditEntry, Health, LogEntry, Plan, PlanResponse, Process, StackKind, StackReq, StackState, StoredAction, Task,
  TaskAuditEntry,
} from './types'
import type { AssetEntry } from './assets'
import type { MarketAccount, MarketListing } from './markets'
import type {
  AssetData, BookConfigData, ChecksConfigReq, ChecksData, CrowdData, EventData, EventType, FaultData, FaultReq,
  MarketData, SimSnapshot,
} from './sim'

const BASE = (import.meta.env.PUBLIC_MANAGER_URL ?? '').replace(/\/$/, '') + '/api'

/** Who the manager attributes control actions from this UI to. */
export const ACTOR = 'ui'

/** One pydantic validation error, as FastAPI returns them in `detail`. */
export type ValidationIssue = {
  loc: (string | number)[]
  msg: string
}

/** The `detail` of a failed request, by the error the manager mapped. */
export type ErrorDetail = string | ValidationIssue[] | {
  message: string
  /** Required tasks that aren't running and can't be auto-started (409) */
  missing: string[]
} | {
  message: string
  /** Processes whose requirements form a cycle (422) */
  cycle: string[]
} | {
  message: string
  /** Why a stack plan wasn't applied (409): it changed since it was shown, or an error blocks it */
  reason: 'changed' | 'blocked'
  /** The plan as it stands now, to show again */
  plan: Plan
}

/** A non-2xx response, with the manager's `detail` when it sent one. */
export class ApiError extends Error {
  status: number
  detail: ErrorDetail | null
  /** Nothing came with the status: a proxy in front of an engine that is down answers like this */
  blank: boolean

  constructor(status: number, statusText: string, detail: ErrorDetail | null, blank = false) {
    super(errorMessage(detail) ?? `${status} ${statusText}`.trim())
    this.status = status
    this.detail = detail
    this.blank = blank
  }

  /** Tasks a start is waiting for, when it failed on unmet dependencies. */
  get missing(): string[] {
    const d = this.detail
    return d && typeof d === 'object' && !Array.isArray(d) && 'missing' in d ? d.missing : []
  }

  /** The current plan, when a stack confirm was rejected (409). */
  get plan(): { reason: 'changed' | 'blocked', plan: Plan } | null {
    const d = this.detail
    return d && typeof d === 'object' && !Array.isArray(d) && 'plan' in d ? { reason: d.reason, plan: d.plan } : null
  }
}

/** A validation message without the prefix its validator adds: "Value error, sell needs a floor" says "sell needs a floor". */
export function plainIssue(msg: string): string {
  const said = msg.replace(/^(Value|Assertion) error, /, '')
  return said || msg
}

function errorMessage(detail: ErrorDetail | null): string | null {
  if (detail === null) return null
  if (typeof detail === 'string') return plainIssue(detail)
  if (Array.isArray(detail)) {
    return detail.map(i => (i.loc.length ? `${i.loc.join('.')}: ` : '') + plainIssue(i.msg)).join('; ')
  }
  return plainIssue(detail.message)
}

/** What is said when no answer came at all, instead of the browser's "Failed to fetch". */
export const NO_ANSWER = 'The engine did not answer.'

/**
 * What an engine that answers with errors said, for the page to say instead of "does not answer"; empty when nothing
 * came from it (no answer, or a gateway's status with nothing in it).
 */
export function engineFault(e: unknown): string {
  if (!(e instanceof ApiError) || e.blank || [502, 503, 504].includes(e.status)) return ''
  return e.detail === null ? e.message : `${e.status}: ${e.message}`
}

/** A readable message for anything a request may throw. */
export function describeError(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method }
  if (body !== undefined) {
    init.headers = { 'Content-Type': 'application/json' }
    init.body = JSON.stringify(body)
  }
  let r: Response
  try {
    r = await fetch(`${BASE}${path}`, init)
  } catch (e) {
    // A request given up on purpose stays what it is.
    if (e instanceof DOMException && e.name === 'AbortError') throw e
    throw new Error(NO_ANSWER)
  }
  if (!r.ok) {
    const text = await r.text().catch(() => '')
    let json: { detail?: ErrorDetail } | null = null
    try { json = JSON.parse(text) as { detail?: ErrorDetail } | null } catch { /* no JSON: the status says it */ }
    throw new ApiError(r.status, r.statusText, json?.detail ?? null, !text.trim())
  }
  if (r.status === 204) return undefined as T
  return r.json() as Promise<T>
}

function taskPath(process: string, id: string, suffix = ''): string {
  return `/task/${encodeURIComponent(process)}/${encodeURIComponent(id)}${suffix}`
}

function query(params: Record<string, string | number | boolean | string[] | undefined>): string {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (Array.isArray(v)) v.forEach(x => q.append(k, x))
    else if (v !== undefined) q.set(k, String(v))
  }
  const s = q.toString()
  return s ? `?${s}` : ''
}

// ── reads ────────────────────────────────────────────────────────────────────

export async function fetchHealth(): Promise<Health> {
  try {
    return await request<Health>('GET', '/health')
  } catch (e) {
    return { status: 'offline', fault: engineFault(e) || undefined }
  }
}

export function fetchTasks(): Promise<Task[]> {
  return request('GET', '/tasks')
}

export function fetchTasksHistory(): Promise<Task[]> {
  return request('GET', '/tasks/history')
}

export function fetchTask(process: string, id: string): Promise<Task> {
  return request('GET', taskPath(process, id))
}

export function fetchTaskLogs(
  process: string,
  id: string,
  opts: { limit?: number, before?: number, level?: string, start?: number, attempt?: number } = {},
): Promise<LogEntry[]> {
  return request('GET', taskPath(process, id, '/logs') + query(opts))
}

/** Every attempt of every start, newest first. */
export function fetchTaskAttempts(process: string, id: string): Promise<Attempt[]> {
  return request('GET', taskPath(process, id, '/attempts'))
}

export function fetchProcesses(): Promise<Process[]> {
  return request('GET', '/processes')
}

// ── control (attributed to `ACTOR`) ──────────────────────────────────────────

export function startTask(process: string, id: string, params: Record<string, unknown>): Promise<Task> {
  return request('POST', taskPath(process, id) + query({ actor: ACTOR }), { params })
}

/** Stop the task if active, then start it with `params`, or its current ones. */
export function restartTask(process: string, id: string, params?: Record<string, unknown>): Promise<Task> {
  return request('POST', taskPath(process, id, '/restart') + query({ actor: ACTOR }), params === undefined ? {} : { params })
}

export function stopTask(process: string, id: string): Promise<void> {
  return request('DELETE', taskPath(process, id) + query({ actor: ACTOR }))
}

/** Stop the task if active and delete it with its logs and attempts. */
export function purgeTask(process: string, id: string): Promise<void> {
  return request('DELETE', taskPath(process, id) + query({ actor: ACTOR, purge: true }))
}

export function clearTaskLogs(process: string, id: string): Promise<void> {
  return request('DELETE', taskPath(process, id, '/logs'))
}

// ── stacks (writes plan without `confirm`, apply with it; attributed to `ACTOR`) ──

function stackPath(name: string, suffix = ''): string {
  return `/stacks/${encodeURIComponent(name)}${suffix}`
}

export function fetchStacks(): Promise<StackState[]> {
  return request('GET', '/stacks')
}

export function fetchStack(name: string): Promise<StackState> {
  return request('GET', stackPath(name))
}

/** A stack audit entry as stored by any engine: an older one's plan has neither `errors` nor `warnings`. */
function whole(e: AuditEntry): AuditEntry {
  return e.plan ? { ...e, plan: { ...e.plan, errors: e.plan.errors ?? [], warnings: e.plan.warnings ?? [] } } : e
}

/** Pauses, applies, resumes and deletes of a stack, newest first. */
export async function fetchStackAudit(name: string, limit = 50): Promise<AuditEntry[]> {
  const entries: AuditEntry[] = await request('GET', stackPath(name, '/audit') + query({ limit }))
  return entries.map(whole)
}

/** How many entries `fetchAudit` asks for unless told otherwise: an answer shorter than this is the whole history. */
export const AUDIT_LIMIT = 100

/**
 * The engine's stored history, newest first: every stack's changes and every task's direct starts, restarts and
 * stops in one list, also of stacks and tasks that are gone. What the engine did on its own (auto-starts, cascaded
 * stops, giving up after the last attempt) is not stored: only the live feed has it.
 */
export async function fetchAudit(limit = AUDIT_LIMIT): Promise<StoredAction[]> {
  const entries: StoredAction[] = await request('GET', '/audit' + query({ limit }))
  return entries.map(e => 'stack' in e ? whole(e) : e)
}

/** The registered stack kinds, each with its params schema. */
export function fetchStackKinds(): Promise<StackKind[]> {
  return request('GET', '/stack-kinds')
}

/** Plan a stack's desired tasks (or a class stack's kind and params); with `confirm`, apply exactly that plan. Creates the stack if new. */
export function putStack(name: string, req: StackReq, confirm?: string): Promise<PlanResponse> {
  return request('PUT', stackPath(name) + query({ actor: ACTOR, confirm }), req)
}

/** Plan pausing a stack: stop every task of it, dependents first; with `confirm`, do it. */
export function pauseStack(name: string, confirm?: string): Promise<PlanResponse> {
  return request('POST', stackPath(name, '/pause') + query({ actor: ACTOR, confirm }))
}

/** Plan putting the stored stack back as declared; with `confirm`, apply it. */
export function resumeStack(name: string, confirm?: string): Promise<PlanResponse> {
  return request('POST', stackPath(name, '/resume') + query({ actor: ACTOR, confirm }))
}

/** Plan removing a stack: stop its tasks, or with `release` leave them running unmanaged; with `confirm`, do it. */
export function deleteStack(
  name: string, opts: { release: boolean, confirm?: string },
): Promise<PlanResponse> {
  const { release, confirm } = opts
  return request('DELETE', stackPath(name) + query({ actor: ACTOR, release, confirm }))
}

// ── market picker ────────────────────────────────────────────────────────────

/** Accounts whose markets the catalogue lists. */
export function fetchMarketAccounts(): Promise<MarketAccount[]> {
  return request('GET', '/markets')
}

/** An account's exchanges, markets and the assets they reference. */
export function fetchMarketListing(account: string): Promise<MarketListing> {
  return request('GET', `/markets/${encodeURIComponent(account)}`)
}

// ── asset picker ─────────────────────────────────────────────────────────────

/** Catalogue assets matching `q` (ID, symbol or name), best first; without one, the traded ones. */
export function fetchAssets(q: string, limit = 30): Promise<AssetEntry[]> {
  return request('GET', `/assets${query({ q: q || undefined, limit })}`)
}

/** One catalogue asset; a 404 when the catalogue doesn't have it. */
export function fetchAsset(id: string): Promise<AssetEntry> {
  return request('GET', `/assets/${encodeURIComponent(id)}`)
}

// ── sim (only on a manager over the simulated venue; attributed to `ACTOR`) ──

function simPath(...parts: string[]): string {
  return ['/sim', ...parts.map(encodeURIComponent)].join('/')
}

const actor = () => query({ actor: ACTOR })

export function fetchSim(): Promise<SimSnapshot> {
  return request('GET', '/sim')
}

/** Sim events, oldest first; `before`/`after` are `seq`s, `limit` at most 2000. */
export function fetchSimEvents(
  opts: { after?: number, before?: number, limit?: number, market?: string, type?: EventType[] } = {},
): Promise<EventData[]> {
  return request('GET', '/sim/events' + query(opts))
}

export function setMid(asset: string, mid: string): Promise<AssetData> {
  return request('POST', simPath('assets', asset, 'mid') + actor(), { mid })
}

/** Move an asset's mid by a relative amount: `0.01` is +1 %. */
export function moveMid(asset: string, move: string): Promise<AssetData> {
  return request('POST', simPath('assets', asset, 'mid') + actor(), { move })
}

export function setVolatility(asset: string, volatility: string): Promise<AssetData> {
  return request('PUT', simPath('assets', asset, 'volatility') + actor(), { volatility })
}

/** Change a market's crowd settings; only the given fields change. */
export function patchMarket(market: string, changes: Partial<BookConfigData>): Promise<MarketData> {
  return request('PATCH', simPath('markets', market) + actor(), changes)
}

export function setPaused(paused: boolean): Promise<CrowdData> {
  return request('PUT', simPath('crowd') + actor(), { paused })
}

/** Rebuild every crowd book around its current mid. */
export function regenerateBooks(): Promise<void> {
  return request('POST', simPath('crowd', 'regenerate') + actor())
}

export function addFault(fault: FaultReq, label: string | null = null): Promise<FaultData> {
  return request('POST', simPath('faults') + actor(), { fault, label })
}

export function removeFault(id: number): Promise<void> {
  return request('DELETE', simPath('faults', String(id)) + actor())
}

export function clearFaults(): Promise<void> {
  return request('DELETE', simPath('faults') + actor())
}

/** Restart the checks from now, with a new config or the current one. */
export function resetChecks(config?: ChecksConfigReq): Promise<ChecksData> {
  return request('POST', simPath('checks', 'reset') + actor(), config)
}

/** Kill a running task without its `shutdown()`; `restart` starts it again with the same params. */
export function killTask(process: string, id: string, restart: boolean): Promise<void> {
  return request('POST', simPath('tasks', process, id, 'kill') + actor(), { restart })
}
