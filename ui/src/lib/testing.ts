// Test helpers: mount a component in jsdom, and a fake engine behind `fetch`.

import type { ComponentProps, ComponentType, SvelteComponent } from 'svelte'

/** Mount `Comp` in a fresh element attached to the document. */
export function mount<C extends SvelteComponent>(Comp: ComponentType<C>, props: ComponentProps<C>): { target: HTMLElement, component: C } {
  const target = document.createElement('div')
  document.body.appendChild(target)
  return { target, component: new Comp({ target, props }) }
}

/** One request the fake engine got. */
export type Call = {
  method: string
  /** Path after `/api`, without the query */
  path: string
  query: Record<string, string>
  body: unknown
}

/** What the fake engine answers: a JSON body, with a status (200 by default). */
export type Reply = { status?: number, json?: unknown }

/** Replace `fetch` with `answer`, recording every call; returns the calls. */
export function fakeEngine(answer: (c: Call) => Reply): Call[] {
  const calls: Call[] = []
  globalThis.fetch = (async (input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://engine')
    const c: Call = {
      method: init?.method ?? 'GET',
      path: url.pathname.replace(/^\/api/, ''),
      query: Object.fromEntries(url.searchParams),
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    }
    calls.push(c)
    const r = answer(c)
    const status = r.status ?? 200
    return { ok: status < 300, status, statusText: String(status), json: async () => r.json, text: async () => r.json === undefined ? '' : JSON.stringify(r.json) } as Response
  }) as typeof fetch
  return calls
}

/** Let pending promises and Svelte updates run. */
export async function settle(times = 5) {
  for (let i = 0; i < times; i++) await new Promise(r => setTimeout(r, 0))
}
