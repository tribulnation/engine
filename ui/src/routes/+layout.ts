import { redirect } from '@sveltejs/kit'
import { legacyPath } from '$lib/routes'

export const ssr = false
export const prerender = false

/** Links from before pages had paths (`/#stacks/<name>`, `/#metrics`) open the page they meant. */
export function load({ url }) {
  // Only at the root, where those links pointed. The redirect drops the hash, and this runs again at the new path.
  const to = url.pathname === '/' ? legacyPath(location.hash) : null
  if (to) redirect(307, to)
}
