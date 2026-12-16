// The Sim panel's feed: `/api/sim/ws`, falling back to polling `GET /api/sim` while it's
// unreachable. The same URL rules and backoff as the main feed (`ws.ts`).

import * as api from './api'
import { clearSim, handleSimMessage } from './sim'
import type { SimMessage } from './sim'

function simWsUrl(): string {
  if (import.meta.env.PUBLIC_WS_URL) return (import.meta.env.PUBLIC_WS_URL as string).replace(/\/api\/ws$/, '/api/sim/ws')
  const base = (import.meta.env.PUBLIC_MANAGER_URL ?? '').replace(/\/$/, '')
  const proto = location.protocol === 'https:' ? 'wss' : 'ws'
  return base ? base.replace(/^https?/, proto) + '/api/sim/ws' : `${proto}://${location.host}/api/sim/ws`
}

/** Keep the sim stores current until `destroy()`, which also clears them. */
export function createSimFeed() {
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

  function poll() {
    api.fetchSim().then(s => { if (!destroyed) handleSimMessage(s) }).catch(() => { /* the main feed reports the manager offline */ })
  }

  function startPoll() {
    stopPoll()
    poll()
    pollTimer = setInterval(poll, 1000)
  }

  function connect() {
    if (destroyed) return
    try {
      ws = new WebSocket(simWsUrl())
    } catch {
      scheduleReconnect()
      return
    }
    ws.onopen = () => {
      attempt = 0
      stopPoll()
      stopReconnect()
    }
    ws.onmessage = e => {
      try {
        handleSimMessage(JSON.parse(e.data as string) as SimMessage)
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
    if (attempt > 3) {
      // Poll after 3 failed attempts, and retry the websocket every 30s.
      if (!pollTimer) startPoll()
      reconnectTimer = setTimeout(() => {
        if (!destroyed && pollTimer) {
          attempt = 0
          connect()
        }
      }, 30000)
      return
    }
    reconnectTimer = setTimeout(connect, Math.min(1000 * 2 ** (attempt - 1), 10000))
  }

  connect()

  return {
    destroy() {
      destroyed = true
      ws?.close()
      stopPoll()
      stopReconnect()
      clearSim()
    },
  }
}
