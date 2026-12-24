import { error } from '@sveltejs/kit'

/** The component gallery is a tool for whoever builds a page: it exists on the dev server only. */
export function load() {
  if (!import.meta.env.DEV) error(404, 'Not found')
}
