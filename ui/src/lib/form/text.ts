// A param as text: every value of the form is typed in one text cell, so each field's type says how its value reads
// and what a text means. Nothing is cut or rounded: what `showValue` gives, `parseText` reads back as the same value.

import { formatMarketSpec, parseMarketId, parseMarketSpec } from '$lib/markets'
import type { FormField, FormUnion } from '$lib/types'
import { isRecord, noneText } from '$lib/utils'

export type Parsed = { ok: true, value: unknown } | { ok: false, error: string }

/** One choice a cell offers under it. */
export type Option = {
  value: string
  /** A few words beside it */
  note?: string
  /** Catalogue icons, shown in the list only */
  icons?: { src?: string, label: string }[]
}

const ok = (value: unknown): Parsed => ({ ok: true, value })
const bad = (error: string): Parsed => ({ ok: false, error })

// ── durations and times ──────────────────────────────────────────────────────

const ISO_DURATION = /^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$/i
/** Any other duration the engine reads (`-PT1M30S`, `P1W`, `00:05:00`): shown and sent as it is. */
const OTHER_DURATION = /^[-+]?P[\dA-Z.,]+$|^[-+]?(?:\d+ )?\d+:\d\d(?::\d\d(?:\.\d+)?)?$/i
/** Nanoseconds in each unit: the sums are done in whole numbers, so nothing is rounded. */
const UNIT_NS: Record<string, bigint> = { d: 86_400_000_000_000n, h: 3_600_000_000_000n, m: 60_000_000_000n, s: 1_000_000_000n, ms: 1_000_000n }

function isoParts(iso: string): string[] | null {
  const m = ISO_DURATION.exec(iso)
  return m && iso.toUpperCase() !== 'P' && !/T$/i.test(iso) ? m.slice(1).map(x => x ?? '0') : null
}

/** `PT1H30M` as `1h 30m`, exactly; anything that is no such duration as it is. */
export function showDuration(iso: string): string {
  const parts = isoParts(iso)
  if (!parts) return iso
  return parts.map((n, i) => Number(n) ? `${n}${'dhms'[i]}` : '').filter(Boolean).join(' ') || '0s'
}

/** A decimal count of a unit in nanoseconds; null when it is finer than one. */
function nanos(count: string, unit: string): bigint | null {
  const [whole, frac = ''] = count.split('.')
  const scaled = BigInt(whole + frac) * UNIT_NS[unit]
  const div = 10n ** BigInt(frac.length)
  return scaled % div === 0n ? scaled / div : null
}

/** `90`, `1h 30m`, `250ms` or `PT1H30M` as the ISO duration the engine takes, to the digit; null for anything else. */
export function parseDuration(text: string): string | null {
  const t = text.trim()
  const iso = /^P/i.test(t) ? isoParts(t) : null
  // One the cell shows as it is reads back as it is.
  if (!iso && OTHER_DURATION.test(t)) return t
  let total = 0n
  const add = (count: string, unit: string) => {
    const n = nanos(count, unit)
    if (n === null) return false
    total += n
    return true
  }
  if (iso) {
    if (!iso.every((n, i) => add(n, 'dhms'[i]))) return null
  } else if (/^\d+(\.\d+)?$/.test(t)) {
    if (!add(t, 's')) return null
  } else if (/^(\s*\d+(\.\d+)?\s*(ms|d|h|m|s))+$/i.test(t)) {
    for (const m of t.matchAll(/(\d+(?:\.\d+)?)\s*(ms|d|h|m|s)/gi)) if (!add(m[1], m[2].toLowerCase())) return null
  } else return null
  const d = total / UNIT_NS.d
  const h = total % UNIT_NS.d / UNIT_NS.h
  const min = total % UNIT_NS.h / UNIT_NS.m
  const ns = total % UNIT_NS.m
  const frac = (ns % UNIT_NS.s).toString().padStart(9, '0').replace(/0+$/, '')
  const s = `${ns / UNIT_NS.s}${frac ? `.${frac}` : ''}`
  const time = `${h ? `${h}H` : ''}${min ? `${min}M` : ''}${ns || (!d && !h && !min) ? `${s}S` : ''}`
  return `P${d ? `${d}D` : ''}${time ? `T${time}` : ''}`
}

const TIME = /^(\d{4}-\d\d-\d\d)(?:[ T](\d\d:\d\d)(?::(\d\d)(\.\d+)?)?)?\s*(Z|UTC|[+-]\d\d:?\d\d)?$/i

/**
 * An ISO time as `2026-12-24 15:00 UTC`, read from its text, so nothing moves: its seconds show when it has any, a
 * time without a zone shows without one, another zone as it is. Anything else as it is.
 */
export function showTime(iso: string): string {
  const m = /^\d{4}-\d\d-\d\dT/.test(iso) ? TIME.exec(iso) : null
  if (!m) return iso
  const seconds = m[3] && (m[3] !== '00' || m[4]) ? `:${m[3]}${m[4] ?? ''}` : ''
  const zone = !m[5] ? '' : /^(z|[+-]00:?00)$/i.test(m[5]) ? ' UTC' : ` ${m[5]}`
  return `${m[1]} ${m[2]}${seconds}${zone}`
}

/** `2026-12-24 15:00 UTC`, or any ISO time, as an ISO time with the zone it was typed with (none stays none); null for anything else. */
export function parseTime(text: string): string | null {
  const m = TIME.exec(text.trim())
  if (!m) return null
  const zone = !m[5] ? '' : /^(z|utc)$/i.test(m[5]) ? 'Z' : m[5]
  const iso = `${m[1]}T${m[2] ?? '00:00'}:${m[3] ?? '00'}${m[4] ?? ''}`
  return isNaN(new Date(`${iso.slice(0, 19)}Z`).getTime()) ? null : iso + zone
}

// ── what a field is, as a cell ───────────────────────────────────────────────

/** How a field's cell reads its text. */
export type CellKind = 'bool' | 'choice' | 'number' | 'duration' | 'time' | 'spec' | 'specs' | 'ids' | 'json' | 'text'

export function cellKind(f: FormField): CellKind {
  if (f.type === 'boolean') return 'bool'
  if (f.type === 'enum') return 'choice'
  if (f.type === 'number' || f.type === 'integer') return 'number'
  if (f.type === 'market-spec') return 'spec'
  // A list of ids, or of markets with their multipliers, is typed with commas; a dict of them stays JSON.
  if (f.item) return f.type !== 'array' ? 'json' : f.item === 'market-spec' ? 'specs' : 'ids'
  if (f.json || f.type === 'object' || f.type === 'array') return 'json'
  if (f.hint === 'duration') return 'duration'
  if (f.hint === 'date-time') return 'time'
  return 'text'
}

/** JSON on one line, with room to read it. */
function jsonLine(v: unknown): string {
  return JSON.stringify(v, null, 1).replace(/\n\s*/g, ' ')
}

/** A list of plain values reads as `a, b`; one whose items a comma would break, as JSON. */
function plainList(v: unknown): string | null {
  if (!Array.isArray(v) || !v.length) return null
  const plain = v.every(x => typeof x === 'number' || (typeof x === 'string' && /^[^\s,"'[\]{}][^,"[\]{}]*$/.test(x) && x.trim() === x && bare(x) === x))
  return plain ? v.join(', ') : null
}

/** What one word of a plain list means: a number, true, false or null as JSON reads them, anything else as text. */
function bare(word: string): unknown {
  try {
    const v: unknown = JSON.parse(word)
    return typeof v === 'object' && v !== null ? word : v
  } catch {
    return word
  }
}

/** A value as the text of its cell; empty for none. */
export function showValue(f: FormField, v: unknown): string {
  if (v === undefined || v === null || v === '') return ''
  const kind = cellKind(f)
  if (kind === 'spec') return specText(v)
  if (kind === 'specs' && Array.isArray(v)) return v.map(specText).join(', ')
  if (kind === 'ids' && Array.isArray(v) && v.every(x => typeof x === 'string')) return v.join(', ')
  if (kind === 'json') return (f.type === 'array' ? plainList(v) : null) ?? jsonLine(v)
  if (typeof v === 'object') return jsonLine(v)
  if (kind === 'duration') return showDuration(String(v))
  if (kind === 'time') return showTime(String(v))
  return String(v)
}

/** A market, with its multiplier when it has one: `hl:perp:kPEPE x1000`. */
function specText(v: unknown): string {
  const spec = parseMarketSpec(v)
  return spec.multiplier ? `${spec.market} x${spec.multiplier}` : spec.market
}

const SPEC = /^(\S+)(?:\s*[x×*]\s*(\S+))?$/
const MARKET_HINT = 'account:exchange:market'
const SPEC_HINT = `${MARKET_HINT}, with x1000 after it for a multiplier`

/** A spec's text as its value; null when its market is no market id. */
function readSpec(text: string): unknown {
  const m = SPEC.exec(text)
  return m && parseMarketId(m[1]) ? formatMarketSpec(m[1], m[2] ?? '') : null
}

const NUMBER = /^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i
const YES = new Set(['true', 't', 'yes', 'y', 'on', '1'])
const NO = new Set(['false', 'f', 'no', 'n', 'off', '0'])

/** What a text means for a field: its value (undefined for an empty text), or why it is none, in a few words. */
export function parseText(f: FormField, text: string): Parsed {
  const t = text.trim()
  if (!t) return ok(undefined)
  // What the empty cell reads, typed in, is the empty cell: `none` is no text to send.
  const blank = emptyWord(f)
  if (blank !== null && !['json', 'choice', 'bool'].includes(cellKind(f)) && [blank.toLowerCase(), 'none', 'null'].includes(t.toLowerCase())) return ok(undefined)
  switch (cellKind(f)) {
    case 'bool':
      return YES.has(t.toLowerCase()) ? ok(true) : NO.has(t.toLowerCase()) ? ok(false) : bad('true or false')
    case 'choice': {
      // An enum's value is sent as text, as the control it replaced did.
      const all = f.enum.map(String)
      const hit = all.find(x => x === t) ?? all.find(x => x.toLowerCase() === t.toLowerCase())
        ?? (all.filter(x => x.toLowerCase().startsWith(t.toLowerCase())).length === 1 ? all.find(x => x.toLowerCase().startsWith(t.toLowerCase())) : undefined)
      return hit !== undefined ? ok(hit) : bad(`one of ${all.join(', ')}`)
    }
    case 'number':
      if (!NUMBER.test(t)) return bad('a number, like 1000 or 0.5')
      if (f.type === 'integer' && !Number.isInteger(Number(t))) return bad('a whole number')
      // A float the engine cannot hold would be sent as nothing.
      if (!f.decimal && !Number.isFinite(Number(t))) return bad('too large a number')
      // A decimal keeps the digits as typed.
      return ok(f.decimal ? t : Number(t))
    case 'duration': {
      const iso = parseDuration(t)
      return iso ? ok(iso) : bad('a duration, like 30s, 5m or 1h 30m')
    }
    case 'time': {
      const iso = parseTime(t)
      return iso ? ok(iso) : bad('a time, like 2026-12-24 15:00')
    }
    case 'spec': {
      const spec = readSpec(t)
      return spec ? ok(spec) : bad(SPEC_HINT)
    }
    case 'specs': {
      const all = t.split(',').map(x => x.trim()).filter(Boolean).map(readSpec)
      return all.every(x => x) ? ok(all) : bad(`${SPEC_HINT}; commas between markets`)
    }
    case 'ids':
      return ok(t.split(/[\s,]+/).filter(Boolean))
    case 'json': {
      const list = f.type === 'array'
      if (list && !t.startsWith('[')) return ok(t.split(',').map(x => x.trim()).filter(Boolean).map(bare))
      try {
        const v: unknown = JSON.parse(t)
        if (f.type === 'array' && !Array.isArray(v)) return bad('a list, like a, b or ["a", "b"]')
        if (f.type === 'object' && v !== null && !isRecord(v)) return bad('an object, like {"key": "value"}')
        return ok(v)
      } catch {
        return bad('not valid JSON')
      }
    }
    default:
      if (f.type === 'market' && !parseMarketId(t)) return bad(MARKET_HINT)
      // An id has no spaces around it; any other text is kept as typed.
      return ok(f.type === 'string' ? text : t)
  }
}

/** What an empty cell stands for, in grey: its default, what the schema says a blank means, `required`, or `none`. */
export function placeholderOf(f: FormField): string {
  return defaultText(f) ?? (f.required && f.default === undefined ? 'required' : noneText(f) ?? 'none')
}

function defaultText(f: FormField): string | null {
  if (f.default === undefined || f.default === null || f.default === '') return null
  const text = showValue(f, f.default)
  return text && text !== '{}' && text !== '[]' ? text : null
}

/** The word an empty cell reads when it stands for nothing at all (`none`, or what the schema calls it); null when it stands for a default or must be filled in. */
function emptyWord(f: FormField): string | null {
  return defaultText(f) !== null || (f.required && f.default === undefined) ? null : noneText(f) ?? 'none'
}

/** The choices a field has by its schema alone: an enum's values, true and false. */
export function staticOptions(f: FormField): Option[] | null {
  const kind = cellKind(f)
  const note = (v: unknown) => f.default !== undefined && f.default !== null && String(f.default) === String(v) ? 'default' : undefined
  if (kind === 'bool') return [true, false].map(v => ({ value: String(v), note: note(v) }))
  if (kind === 'choice') return f.enum.map(v => ({ value: String(v), note: note(v) }))
  return null
}

/** A description's first sentence. */
export function firstSentence(text: string | null | undefined): string {
  const line = (text ?? '').trim().split('\n')[0]
  const end = line.search(/\.(\s|$)/)
  return end < 0 ? line : line.slice(0, end + 1)
}

/** The field that picks the variant of a tagged union: its tag, with a choice per variant. */
export function tagField(union: FormUnion, required: boolean): FormField {
  return { key: union.tag, title: union.tag, type: 'enum', enum: union.variants.map(v => v.value), default: undefined, required }
}

/** The choices of a tag: each variant, with what it is. */
export function tagOptions(union: FormUnion): Option[] {
  return union.variants.map(v => ({ value: v.value, note: firstSentence(v.description).replace(/`/g, '') || undefined }))
}

/** A key the schema does not have: kept, and edited as JSON. */
export function extraField(key: string): FormField {
  return { key, title: key, type: 'string', json: true, enum: [], default: undefined, required: false, description: 'Not in the schema: kept as it is, edited as JSON.' }
}

/** The options that answer what was typed: every word of it is in the option; the one it names in full first, then those that start with it. */
export function matching(options: Option[], text: string): Option[] {
  const t = text.trim().toLowerCase()
  if (!t) return options
  const words = t.split(/\s+/)
  const hit = options.filter(o => words.every(w => `${o.value} ${o.note ?? ''}`.toLowerCase().includes(w)))
  const rank = (o: Option) => o.value.toLowerCase() === t ? 0 : o.value.toLowerCase().startsWith(t) ? 1 : 2
  return [0, 1, 2].flatMap(r => hit.filter(o => rank(o) === r))
}
