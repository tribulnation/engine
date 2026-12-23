// Every page's address. Views build links with these, never by hand, so a URL can be reloaded, shared and gone Back to.
//
//   /  and  /tasks?q=&stopped=     Tasks
//   /tasks/new?process=<name>      Start a task (without `process`: pick one first)
//   /tasks/<process>/<id>?tab=&q=
//   /tasks/<process>/<id>/edit     Edit a task's params
//   /stacks?q=                     Stacks
//   /stacks/new                    Declare a stack
//   /stacks/<name>?tab=
//   /stacks/<name>/edit?task=      Edit a stack's declaration (`task`: the column to open on)
//   /processes?tab=                Processes (`tab=requirements` is the graph)
//   /processes/<name>
//   /metrics?range=&metric=
//   /activity?q=
//   /sim?tab=

/** Query values; empty, null and undefined ones are left out of the URL. */
export type Query = Record<string, string | number | null | undefined>

export const PAGES = {
  tasks: '/tasks',
  stacks: '/stacks',
  processes: '/processes',
  metrics: '/metrics',
  activity: '/activity',
  sim: '/sim',
} as const

export type PageId = keyof typeof PAGES

/** `path` with `query` appended. */
export function withQuery(path: string, query: Query = {}): string {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(query)) if (v != null && v !== '') q.set(k, String(v))
  const s = q.toString()
  return s ? `${path}?${s}` : path
}

/** A task's page, from its key `process/id`. */
export function taskHref(key: string, query?: Query): string {
  const i = key.indexOf('/')
  return withQuery(`/tasks/${encodeURIComponent(key.slice(0, i))}/${encodeURIComponent(key.slice(i + 1))}`, query)
}

/** The form that starts a task; without a process it asks for one first. */
export function newTaskHref(process?: string): string {
  return withQuery('/tasks/new', { process })
}

/** The form that edits a task's params, from its key `process/id`. */
export function editTaskHref(key: string): string {
  return `${taskHref(key)}/edit`
}

export function stackHref(name: string, query?: Query): string {
  return withQuery(`/stacks/${encodeURIComponent(name)}`, query)
}

/** The form that declares a new stack. */
export function newStackHref(): string {
  return '/stacks/new'
}

/** The form that edits a stack's declaration; with `task` (`process/id`), it opens on that task's column. */
export function editStackHref(name: string, task?: string): string {
  return withQuery(`${stackHref(name)}/edit`, { task })
}

export function processHref(name: string, query?: Query): string {
  return withQuery(`/processes/${encodeURIComponent(name)}`, query)
}

/** Which page a path belongs to: `/` and `/tasks/mid/btc` are under `tasks`; null for a path that is no page. */
export function pageOf(pathname: string): PageId | null {
  const first = pathname.split('/')[1] ?? ''
  if (first === '') return 'tasks'
  return Object.hasOwn(PAGES, first) ? first as PageId : null
}

/** Where a link from before pages had paths now leads: `#stacks`, `#stacks/<name>` and `#metrics`; null for any other hash. */
export function legacyPath(hash: string): string | null {
  const m = /^#(?:(stacks)(?:\/(.+))?|(metrics))$/.exec(hash)
  if (!m) return null
  if (m[3]) return PAGES.metrics
  return m[2] ? `/stacks/${m[2]}` : PAGES.stacks
}
