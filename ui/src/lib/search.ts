// Client-side ranked search, as in an exchange's market search box.

const SEPARATORS = /[\s/:_\-.]+/

/** How well `token` matches `term` (both lowercase): lower is better, null when it doesn't. */
function termScore(term: string, token: string): number | null {
  if (term === token) return 0
  if (term.startsWith(token)) return 1
  if (term.split(SEPARATORS).some(word => word.startsWith(token))) return 2
  if (term.includes(token)) return 3
  return null
}

/**
 * Filter and rank `items` by `query`.
 *
 * The query is split into tokens; an item matches when every token matches one of its
 * `terms`. Exact matches rank before prefixes, prefixes before word prefixes, and those
 * before substrings; within each, a match on an earlier term ranks first. Ties keep the
 * original order; an empty query returns every item.
 */
export function rankedSearch<T>(
  items: readonly T[],
  query: string,
  terms: (item: T) => string[],
): T[] {
  const tokens = query.toLowerCase().split(SEPARATORS).filter(Boolean)
  if (tokens.length === 0) return [...items]

  const scored: { item: T, score: number }[] = []
  for (const item of items) {
    const lowered = terms(item).map(term => term.toLowerCase())
    let score = 0
    for (const token of tokens) {
      const best = Math.min(...lowered.map((term, i) => {
        const match = termScore(term, token)
        return match === null ? Infinity : match * lowered.length + i
      }))
      score += best
      if (score === Infinity) break
    }
    if (score !== Infinity) scored.push({ item, score })
  }
  return scored.sort((a, b) => a.score - b.score).map(({ item }) => item)
}
