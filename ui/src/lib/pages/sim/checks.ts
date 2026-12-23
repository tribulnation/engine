// The Sim page's checks in plain words: what a violation is about, each group's net position as it is now, and
// where to look. The engine sends a violation as one sentence, "<subject>: <what happened>" (`sim/checks.py`).

import { dec } from '$lib/sim'
import type { CheckData, CheckName, ChecksConfigData, ChecksData, MarketData } from '$lib/sim'

/** What a violation is about: a group of markets that should net out, one market, or a task. */
export type Subject = {
  kind: 'group' | 'market' | 'task' | 'other'
  name: string
}

export type Finding = {
  subject: Subject
  /** What happened, without the subject */
  text: string
}

/** A violation's subject and the rest of its sentence. */
export function finding(violation: string, config: ChecksConfigData, markets: readonly string[]): Finding {
  const cut = violation.indexOf(': ')
  if (cut < 0) return { subject: { kind: 'other', name: '' }, text: violation }
  const name = violation.slice(0, cut)
  const kind = Object.hasOwn(config.groups, name) ? 'group' : markets.includes(name) ? 'market' : name.includes('/') ? 'task' : 'other'
  return { subject: { kind, name }, text: violation.slice(cut + 2) }
}

/** A check's violations, newest first. */
export function findings(check: CheckData, config: ChecksConfigData, markets: readonly string[]): Finding[] {
  return [...check.violations].reverse().map(v => finding(v, config, markets))
}

/** "BTC", "BTC and ETH", "BTC, ETH and SOL". */
export function listed(names: string[]): string {
  return names.length <= 1 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

/** One market of a group, with its position on the venue now. */
export type Leg = {
  market: string
  /** What its position counts for in the net; "1" for a plain sum */
  multiplier: string
  /** Signed; null when the venue has no such market */
  position: string | null
}

export type GroupNet = {
  name: string
  legs: Leg[]
  /** The sum of position × multiplier, as it is now; null when a market is missing */
  net: string | null
  target: string
  tolerance: string
  /** The net is further from the target than the tolerance, now */
  off: boolean
}

/** A number as a decimal string without float noise: `0.1 + 0.2` is `0.3`. */
function plain(x: number): string {
  return dec(x.toFixed(10))
}

/** Every group of the checks' config with its net position on the venue now. */
export function groupNets(config: ChecksConfigData, markets: readonly MarketData[]): GroupNet[] {
  return Object.entries(config.groups).map(([name, g]) => {
    const legs = Object.entries(g.markets).map(([market, multiplier]) => ({
      market, multiplier: dec(multiplier), position: markets.find(m => m.id === market)?.position ?? null,
    }))
    const known = legs.every(l => l.position !== null)
    const net = known ? legs.reduce((sum, l) => sum + Number(l.position) * Number(l.multiplier), 0) : null
    return {
      name, legs,
      net: net === null ? null : plain(net),
      target: dec(g.target),
      tolerance: dec(g.tolerance),
      off: net !== null && Math.abs(net - Number(g.target)) > Number(g.tolerance),
    }
  })
}

/** A signed quantity: "+1.904", "−0.5", "0". */
export function signed(x: string | null): string {
  if (x === null) return '–'
  const n = Number(x)
  return n > 0 ? `+${dec(x)}` : n < 0 ? `−${dec(x).replace('-', '')}` : '0'
}

/** What each check makes sure of, in a sentence; the engine's `detail` only lists its config. */
export const CHECK_MEANS: Record<CheckName, string> = {
  no_self_trades: 'No order of an account trades against another order of the same account.',
  no_rule_violations: 'Every order keeps its market’s tick, step, minimum size and minimum value.',
  within_limits: 'No fill takes a position past the limits set for its market.',
  exposure_settles: 'The positions of a group net out to its target, and are back there soon after every fill.',
  no_overshoot: 'A hedge never takes a group’s net position past its target to the other side.',
  beliefs_track: 'What each task believes about its position and orders matches the venue.',
}

/** The checks that group markets: their violations are about a group, and the net as it is now says the most. */
export const GROUP_CHECKS: readonly CheckName[] = ['exposure_settles', 'no_overshoot']

export type Verdict = {
  failing: CheckData[]
  passing: CheckData[]
  /** Not configured */
  off: CheckData[]
}

export function verdict(checks: ChecksData | null): Verdict {
  const of = (status: CheckData['status']) => checks?.checks.filter(c => c.status === status) ?? []
  return { failing: of('fail'), passing: of('pass'), off: of('off') }
}
