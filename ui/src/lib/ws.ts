// Live feed: the manager's websocket, falling back to polling while it's unreachable.

import { get } from 'svelte/store'
import {
  attempts, health, lastRefresh, loaded, logScope, logs, processes, pushControl, selectedKey,
  mergeStates, setTasks, upsertTask, setStacks, upsertStack, removeStack,
} from './stores'
import type { FeedStatus } from './stores'
import type { ControlAction, Health, LogEntry, Process, StackState, Task } from './types'
import * as api from './api'
import { LIVE_LOG_LIMIT } from './config'
import { countLog, inScope } from './logs'

/** Websocket messages, as `manager/wire.py` `Event`. */
export type FeedEvent = {
  t: 'snapshot'
  tasks: Task[]
  processes: Process[]
  health: Health
  history: Task[]
} | {
  t: 'task_update'
  data: Task
} | {
  t: 'task_end'
  key: string
  data: Task
} | {
  t: 'log'
  key: string
  entry: LogEntry
} | {
  t: 'control'
  data: ControlAction
} | {
  /** A State's latest value, at most every 250 ms per State */
  t: 'state'
  key: string
  start: number
  attempt: number
  name: string
  value: unknown
  updated_at: string
  truncated: boolean
} | {
  /** Every stack, right after the snapshot */
  t: 'stacks'
  data: StackState[]
} | {
  /** A stack's spec, status or drift changed */
  t: 'stack'
  data: StackState
} | {
  t: 'stack_removed'
  name: string
} | {
  t: 'ping'
}

function stamp() {
  lastRefresh.set(new Date().toLocaleTimeString('en', { hour12: false }))
}

/** A read of everything failed: the page is offline, and says what the engine answered when it did answer. */
export function lost(e: unknown) {
  health.set({ status: 'offline', fault: api.engineFault(e) || undefined })
}

/** Fetch everything the dashboard lists over HTTP. */
export async function pollOnce() {
  const [live, hist, procs, h, stacks] = await Promise.all([
    api.fetchTasks(),
    api.fetchTasksHistory(),
    api.fetchProcesses(),
    api.fetchHealth(),
    // An engine without stacks answers 404: show none rather than failing the poll.
    api.fetchStacks().catch(() => null),
  ])
  setTasks(live, hist)
  if (stacks) setStacks(stacks)
  processes.set(procs)
  health.set(h)
  stamp()
}

function wsUrl(): string {
  if (import.meta.env.PUBLIC_WS_URL) return import.meta.env.PUBLIC_WS_URL as string
  const base = (import.meta.env.PUBLIC_MANAGER_URL ?? '').replace(/\/$/, '')
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  return base ? base.replace(/^https?/, proto) + '/api/ws' : `${proto}://${location.host}/api/ws`
}

/** Apply one feed event to the stores. */
export function handleEvent(msg: FeedEvent) {
  stamp()
  switch (msg.t) {
    case 'snapshot':
      setTasks(msg.tasks, msg.history)
      processes.set(msg.processes)
      health.set(msg.health)
      break
    case 'task_update':
    case 'task_end':
      upsertTask(msg.data)
      break
    case 'log':
      if (get(selectedKey) !== msg.key) break
      if (inScope(msg.entry, get(logScope))) logs.update(l => [...l, msg.entry].slice(-LIVE_LOG_LIMIT))
      attempts.update(as => countLog(as, msg.entry))
      break
    case 'control':
      pushControl(msg.data)
      break
    case 'state': {
      const { value, updated_at, truncated } = msg
      mergeStates(msg.key, msg.start, msg.attempt, { [msg.name]: { value, updated_at, truncated } })
      break
    }
    case 'stacks':
      setStacks(msg.data)
      break
    case 'stack':
      upsertStack(msg.data)
      break
    case 'stack_removed':
      removeStack(msg.name)
      break
    case 'ping':
      break
  }
}

export function createFeed(onStatus: (s: FeedStatus) => void) {
  let ws: WebSocket | null = null
  let pollTimer: ReturnType<typeof setInterval> | null = null
  let reconnectTimer: ReturnType<typeof setTimeout> | null = null
  let attempt = 0
  let destroyed = false

  function stopPoll() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null }
  }

  function stopReconnect() {
    if (reconnectTimer) { clearTimeout(reconnectTimer); reconnectTimer = null }
  }

  function startPoll() {
    stopPoll()
    pollOnce().catch(lost)
    pollTimer = setInterval(() => {
      pollOnce().catch(lost)
    }, 2000)
    onStatus('polling')
  }

  function connect() {
    if (destroyed) return
    onStatus(attempt === 0 ? 'connecting' : 'reconnecting')
    try {
      ws = new WebSocket(wsUrl())
    } catch {
      scheduleReconnect()
      return
    }
    ws.onopen = () => {
      attempt = 0
      stopPoll()
      stopReconnect()
      onStatus('connected')
    }
    ws.onmessage = e => {
      try {
        handleEvent(JSON.parse(e.data as string) as FeedEvent)
      } catch { /* malformed frame */ }
    }
    ws.onerror = () => { /* onclose always follows */ }
    ws.onclose = () => {
      ws = null
      if (!destroyed) scheduleReconnect()
    }
  }

  function scheduleReconnect() {
    if (destroyed) return
    attempt++
    // The first page of data does not wait for the websocket: where it cannot connect, one read
    // over HTTP fills the page now, and the retries below go on as before. When that read fails too
    // and the page has nothing to show, the engine does not answer: said now, not three retries on.
    if (attempt === 1 && !get(loaded)) pollOnce().catch(e => { if (!get(loaded)) lost(e) })
    if (attempt > 3) {
      // Poll after 3 failed attempts, and retry the websocket every 30s.
      startPoll()
      reconnectTimer = setTimeout(() => {
        if (!destroyed && pollTimer) {
          attempt = 0
          connect()
        }
      }, 30000)
      return
    }
    onStatus('reconnecting')
    reconnectTimer = setTimeout(connect, Math.min(1000 * 2 ** (attempt - 1), 10000))
  }

  connect()

  return {
    destroy() {
      destroyed = true
      ws?.close()
      stopPoll()
      stopReconnect()
    },
  }
}
