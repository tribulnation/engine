// The parameter form as data: a tree of values becomes tables, one per object and per list of objects, with a row per
// param and a column per item. Everything here is pure: the components draw it and call back with a new `Doc`.

import type { FormField, FormUnion } from '$lib/types'
import {
  canonical, fieldIssue, isBlank, isGroup, isRecord, nestedFields, ownIssue, switchVariant, variantOf, variantPath,
} from '$lib/utils'
import type { Issues } from '$lib/utils'
import { cellKind, extraField, parseText, showValue, tagField } from './text'

/** Where a value is in the tree: keys, and indexes of lists. */
export type Path = (string | number)[]

const SEP = '\u001f'
export const pathKey = (path: Path): string => path.join(SEP)

/** What a form edits. It is replaced on every change, never changed in place, so an older one is an undo step. */
export type Doc = {
  values: Record<string, unknown>
  /** Items of what is compared (`base`) that are marked removed, by `pathKey`: they stay in sight, struck, until applied */
  removed: string[]
  /** Text that is no value yet, by the `cellKey` of its cell */
  raw: Record<string, string>
}

export function newDoc(values: Record<string, unknown> = {}): Doc {
  return { values, removed: [], raw: {} }
}

/** One object of a table: the form's root, a nested object, or an item of a list. */
export type Col = {
  path: Path
  value: Record<string, unknown>
  /** What it is compared with; undefined for a new item, and where nothing is compared */
  base: Record<string, unknown> | undefined
  state: 'same' | 'new' | 'removed'
  /** Its fields: its variant's for a tagged union (none before one is picked) */
  fields: FormField[]
  /** Its own path in what is sent, as an issue's `loc` names it; null when it is not sent */
  own: string | null
  /** The path of its fields there: under its variant's `loc` for a tagged union */
  loc: string | null
  /** Whether it is sent: not removed, not an empty row, not an optional object left empty */
  sent: boolean
  /** A list item's number, from 1 */
  head: string
}

export type Row = {
  key: string
  /** The row that picks each item's variant */
  tag: boolean
}

export type Section = {
  id: string
  path: Path
  /** `hedger.hedges`; empty for the root */
  title: string
  /** The group's field; null for the root */
  field: FormField | null
  list: boolean
  union: FormUnion | null
  /** Under a new item: its columns are part of that one change */
  fresh: boolean
  cols: Col[]
  rows: Row[]
  /** The row that tells a list's items apart: their first required text param. It comes first and never hides. */
  keyRow: string | null
  /** What the engine says about the group itself, or about one item as a whole */
  issues: string[]
}

export type FormOpts = {
  /** What the values are compared with (an edit); without it nothing is marked changed */
  base?: Record<string, unknown>
  /** The form sends `pruneValues`: a nested object's blank inputs stand for its field's default */
  pruned?: boolean
  /** The engine's validation issues by `loc` path */
  issues?: Issues
}

/** A section with more rows than this shows only what is set, the rest behind "+ N at default". */
export const FOLD_AFTER = 12

const join = (at: string, key: string | number): string => at ? `${at}.${key}` : String(key)

// ── the tree ─────────────────────────────────────────────────────────────────

export function getAt(root: unknown, path: Path): unknown {
  let v = root
  for (const k of path) v = Array.isArray(v) ? v[k as number] : isRecord(v) ? v[k] : undefined
  return v
}

/** A copy of `root` with `v` at `path`; undefined takes a key out. What is missing on the way is made. */
export function setAt(root: unknown, path: Path, v: unknown): unknown {
  if (!path.length) return v
  const [k, ...rest] = path
  if (typeof k === 'number') {
    const list = Array.isArray(root) ? [...root] : []
    list[k] = setAt(list[k], rest, v) ?? {}
    return list
  }
  const obj: Record<string, unknown> = isRecord(root) ? { ...root } : {}
  const next = setAt(obj[k], rest, v)
  if (next === undefined) delete obj[k]
  else obj[k] = next
  return obj
}

/**
 * The values as they are sent on: items marked removed left out, and an optional object nobody filled in gone. Every
 * other item of a list is sent, an empty one too: what it lacks is said on its cells, never dropped without a word.
 * With `base` (what is there now), an object that is there is kept even when empty, and keys no field covers are
 * kept as they are.
 */
export function tidy(
  values: Record<string, unknown>, fields: FormField[], removed: readonly string[] = [], path: Path = [], base?: Record<string, unknown>,
): Record<string, unknown> {
  const gone = new Set(removed)
  const fieldsOf = (o: Record<string, unknown>, f: FormField) => f.union ? variantOf(f.union, o)?.fields ?? [] : f.fields ?? []
  const walk = (vals: Record<string, unknown>, fs: FormField[], at: Path, was: Record<string, unknown> | undefined): Record<string, unknown> => {
    const out: Record<string, unknown> = {}
    for (const [k, v] of Object.entries(vals)) {
      const f = fs.find(f => f.key === k)
      const p = [...at, k]
      const b = was?.[k]
      if (f && isGroup(f) && f.type === 'array' && Array.isArray(v)) {
        const stored = Array.isArray(b) ? b : []
        out[k] = v.flatMap((x, i) => gone.has(pathKey([...p, i])) ? [] : [isRecord(x) ? walk(x, fieldsOf(x, f), [...p, i], isRecord(stored[i]) ? stored[i] : undefined) : x])
      } else if (f && isGroup(f) && f.type === 'object' && isRecord(v)) {
        const o = walk(v, fieldsOf(v, f), p, isRecord(b) ? b : undefined)
        if (Object.keys(o).length || isRecord(b) || f.required) out[k] = o
      } else out[k] = v
    }
    return out
  }
  return walk(values, fields, path, base)
}

/**
 * `out` (what `values` come to once pruned of their defaults) with every part that was not touched exactly as it is in
 * `base`: a value someone stored on purpose stays, also when it equals its default. `out`, `values` and `base` are
 * walked side by side, so call it before removed items are taken out.
 */
export function asStored(out: unknown, values: unknown, base: unknown): unknown {
  if (base === undefined) return out
  if (canonical(values) === canonical(base)) return base
  if (isRecord(values) && isRecord(base)) {
    const o: Record<string, unknown> = isRecord(out) ? { ...out } : {}
    for (const k of Object.keys(values)) {
      if (!(k in base)) continue
      const kept = asStored(o[k], values[k], base[k])
      if (kept !== undefined) o[k] = kept
    }
    return isRecord(out) || Object.keys(o).length ? o : out
  }
  if (Array.isArray(values) && Array.isArray(base) && Array.isArray(out) && out.length === values.length) {
    return out.map((x, i) => i < base.length ? asStored(x, values[i], base[i]) : x)
  }
  return out
}

// ── values → tables ──────────────────────────────────────────────────────────

function titleOf(path: Path): string {
  return path.map(k => typeof k === 'number' ? k + 1 : k).join('.')
}

/** One table per object and per list of objects, however deep: nesting never indents. */
export function sections(fields: FormField[], doc: Doc, opts: FormOpts = {}): Section[] {
  const out: Section[] = []
  const removed = new Set(doc.removed)
  const issues = opts.issues ?? {}
  const compare = opts.base !== undefined
  const nested = (g: FormField) => opts.pruned ? nestedFields(g) : g.fields ?? []

  const add = (sec: Omit<Section, 'id' | 'title' | 'rows' | 'keyRow'>) => {
    const full: Section = { ...sec, id: pathKey(sec.path), title: titleOf(sec.path), rows: [], keyRow: null }
    const sets = sec.union
      ? sec.union.variants.filter(v => sec.cols.some(c => c.value[sec.union!.tag] === v.value || c.base?.[sec.union!.tag] === v.value)).map(v => v.fields)
      : sec.cols.slice(0, 1).map(c => c.fields)
    const keys: string[] = []
    for (const fs of sets) for (const f of fs) if (!isGroup(f) && !keys.includes(f.key)) keys.push(f.key)
    if (sec.list && sets.length) {
      full.keyRow = keys.find(k => sets.every(fs => fs.some(f => f.key === k && f.required && ['text', 'spec'].includes(cellKind(f))))) ?? null
    }
    const ordered = full.keyRow ? [full.keyRow, ...keys.filter(k => k !== full.keyRow)] : keys
    full.rows = ordered.map(key => ({ key, tag: false }))
    if (sec.union) full.rows.splice(full.keyRow ? 1 : 0, 0, { key: sec.union.tag, tag: true })
    // Keys the schema does not have: kept, each on a row of its own.
    for (const c of sec.cols) {
      if (c.state === 'removed') continue
      for (const k of Object.keys(c.value)) {
        if (k === sec.union?.tag || c.fields.some(f => f.key === k) || full.rows.some(r => r.key === k)) continue
        full.rows.push({ key: k, tag: false })
      }
    }
    out.push(full)
    for (const col of sec.cols) {
      if (col.state === 'removed') continue
      for (const g of col.fields) if (isGroup(g)) group(col, g)
    }
  }

  const group = (col: Col, g: FormField) => {
    const path = [...col.path, g.key]
    const v = col.value[g.key]
    const b = col.base?.[g.key]
    const at = col.loc === null ? null : join(col.loc, g.key)
    const fresh = col.state === 'new'
    const own: string[] = []
    const said = at !== null ? fieldIssue(issues, at, g) : undefined
    if (said) own.push(said)
    if (g.type === 'array') {
      const baseItems = Array.isArray(b) ? b : []
      let n = 0
      const cols = (Array.isArray(v) ? v : []).map((item, i): Col => {
        const p = [...path, i]
        // An item that is no object is kept and sent as it is: its column has no cell.
        const odd = !isRecord(item)
        const value = odd ? {} : item
        const gone = removed.has(pathKey(p))
        const isNew = compare && (fresh || i >= baseItems.length)
        const mine = odd ? [] : g.union ? variantOf(g.union, value)?.fields ?? [] : g.fields ?? []
        const goes = col.sent && !gone
        const sentAt = at !== null && goes ? `${at}.${n}` : null
        if (goes) n++
        const about = ownIssue(issues, sentAt, g.union, value)
        if (about) own.push(`${i + 1}: ${about}`)
        return {
          path: p, value, head: String(i + 1), sent: goes,
          base: isNew || !compare ? undefined : isRecord(baseItems[i]) ? baseItems[i] : {},
          state: gone ? 'removed' : isNew ? 'new' : 'same',
          fields: mine,
          own: sentAt, loc: variantPath(g.union, sentAt, value),
        }
      })
      add({ path, field: g, list: true, union: g.union ?? null, fresh, cols, issues: own })
    } else {
      const value = isRecord(v) ? v : {}
      const fields = g.union ? variantOf(g.union, value)?.fields ?? [] : nested(g)
      const sent = col.sent && (g.required || isRecord(b) || Object.keys(tidy(value, fields, doc.removed, path)).length > 0)
      add({
        path, field: g, list: false, union: g.union ?? null, fresh, issues: own,
        cols: [{
          path, value, head: '', sent, fields,
          base: fresh || !compare ? undefined : isRecord(b) ? b : {},
          state: fresh ? 'new' : 'same',
          own: at, loc: variantPath(g.union, at, value),
        }],
      })
    }
  }

  add({
    path: [], field: null, list: false, union: null, fresh: false, issues: [],
    cols: [{ path: [], value: doc.values, base: opts.base, state: 'same', fields, own: '', loc: '', sent: true, head: '' }],
  })
  return out
}

// ── one cell ─────────────────────────────────────────────────────────────────

export function cellKey(col: Col, row: Row): string {
  return pathKey([...col.path, row.key])
}

/** The element of a cell (`data-k`) or of a table (`data-sec`) under `root`, by its key. */
export function byKey(root: ParentNode | null | undefined, attr: 'k' | 'sec', key: string): HTMLElement | null {
  for (const el of root?.querySelectorAll<HTMLElement>(`[data-${attr}]`) ?? []) if (el.dataset[attr] === key) return el
  return null
}

/** The field a column has on a row; null when its variant has no such param. */
export function cellField(sec: Section, col: Col, row: Row): FormField | null {
  if (row.tag) return sec.union ? tagField(sec.union, sec.list || !!sec.field?.required) : null
  const f = col.fields.find(f => f.key === row.key)
  if (f) return isGroup(f) ? null : f
  return row.key in col.value ? extraField(row.key) : null
}

/** A blank stands for its default; 0.5 and "0.5" are one value (a decimal is stored as text). */
function effective(f: FormField, v: unknown): unknown {
  const x = isBlank(v) ? f.default ?? null : v
  return typeof x === 'number' ? String(x) : x
}

/** Kinds whose value can be written in more than one way: two that read the same in the cell are one value. */
const BY_TEXT = new Set(['spec', 'specs', 'time', 'duration'])

/** Whether two values of a field are different in effect. */
export function differs(f: FormField, a: unknown, b: unknown): boolean {
  const [x, y] = [effective(f, a), effective(f, b)]
  if (BY_TEXT.has(cellKind(f))) return showValue(f, x) !== showValue(f, y)
  return canonical(x) !== canonical(y)
}

/** Whether a cell differs from what it is compared with. */
export function cellChanged(sec: Section, col: Col, row: Row): boolean {
  const f = cellField(sec, col, row)
  return !!f && col.state === 'same' && col.base !== undefined && differs(f, col.value[row.key], col.base[row.key])
}

/** A value its item had and its new variant has no place for; undefined when there is none. */
export function droppedValue(sec: Section, col: Col, row: Row): unknown {
  if (col.state !== 'same' || !col.base || cellField(sec, col, row) || isBlank(col.base[row.key])) return undefined
  return col.base[row.key]
}

/** What a cell held before the edit, as text. */
export function wasText(f: FormField, base: unknown): string {
  return showValue(f, isBlank(base) ? f.default : base) || 'none'
}

/** The engine's issue on a cell. */
export function cellIssue(issues: Issues, col: Col, f: FormField): string | undefined {
  return col.loc === null ? undefined : fieldIssue(issues, join(col.loc, f.key), f)
}

/** The `loc` path of a cell in what is sent; null when its item is not sent. */
export function cellLoc(col: Col, row: Row): string | null {
  return col.loc === null ? null : join(col.loc, row.key)
}

// ── changes to the values ────────────────────────────────────────────────────

function withValues(doc: Doc, values: unknown, drop?: string): Doc {
  const raw = drop !== undefined && drop in doc.raw ? Object.fromEntries(Object.entries(doc.raw).filter(([k]) => k !== drop)) : doc.raw
  return { ...doc, values: values as Record<string, unknown>, raw }
}

/**
 * A cell set to a value; a blank one takes its key out, so the field follows its default. A value that comes to what
 * the item had is stored as it was, so an edit taken back by hand sends exactly what was there.
 */
export function setCell(doc: Doc, sec: Section, col: Col, row: Row, value: unknown): Doc {
  const key = cellKey(col, row)
  if (row.tag && sec.union) {
    // An item of a list is always one of its variants; an object that may be none goes when its variant is cleared.
    if (isBlank(value)) return sec.list ? doc : withValues(doc, setAt(doc.values, col.path, undefined), key)
    const next = switchVariant(sec.union, col.value, String(value))
    // Back on the variant it had: what the other one had no place for comes back.
    if (col.base && col.base[sec.union.tag] === value) {
      for (const f of variantOf(sec.union, col.base)?.fields ?? []) {
        if (next[f.key] === undefined && col.base[f.key] !== undefined) next[f.key] = col.base[f.key]
      }
    }
    return withValues(doc, setAt(doc.values, col.path, next), key)
  }
  const f = cellField(sec, col, row) ?? extraField(row.key)
  let v = isBlank(value) ? undefined : value
  if (col.state === 'same' && col.base && !differs(f, v, col.base[row.key])) v = col.base[row.key]
  return withValues(doc, setAt(doc.values, [...col.path, row.key], v), key)
}

/** A cell left holding text that is no value: the text is kept and said to be wrong, the value stays as it was. */
export function setRaw(doc: Doc, col: Col, row: Row, text: string): Doc {
  return { ...doc, raw: { ...doc.raw, [cellKey(col, row)]: text } }
}

/** A cell put back to what its item had, a dropped value included (its variant comes back with it). */
export function putBack(doc: Doc, sec: Section, col: Col, row: Row): Doc {
  if (!col.base) return doc
  if (sec.union && (row.tag || !cellField(sec, col, row))) {
    return setCell(doc, sec, col, { key: sec.union.tag, tag: true }, col.base[sec.union.tag])
  }
  return withValues(doc, setAt(doc.values, [...col.path, row.key], col.base[row.key]), cellKey(col, row))
}

/** One more item at the end of a list, so the others keep their numbers: empty (on a union's first variant), or `item`. */
export function addItem(doc: Doc, sec: Section, item?: Record<string, unknown>): Doc {
  const first = sec.union?.variants[0]
  const next = item ?? (first && sec.union ? { [sec.union.tag]: first.value } : {})
  const list = getAt(doc.values, sec.path)
  return withValues(doc, setAt(doc.values, sec.path, [...(Array.isArray(list) ? list : []), next]))
}

/** A copy of an item's values, to add as a new one. */
export function copyOf(col: Col): Record<string, unknown> {
  return JSON.parse(JSON.stringify(col.value)) as Record<string, unknown>
}

/**
 * An item taken out of its list. One that is compared stays where it is, marked removed, so the others keep their
 * numbers and it can be put back; a new one goes at once.
 */
export function removeItem(doc: Doc, sec: Section, col: Col): Doc {
  if (col.state === 'same' && col.base) return { ...doc, removed: [...doc.removed, pathKey(col.path)] }
  const at = col.path[col.path.length - 1] as number
  const list = getAt(doc.values, sec.path)
  if (!Array.isArray(list)) return doc
  // Text held by the cells of the items after it moves up with them.
  const prefix = pathKey(sec.path) + SEP
  const raw: Record<string, string> = {}
  for (const [k, text] of Object.entries(doc.raw)) {
    if (!k.startsWith(prefix)) { raw[k] = text; continue }
    const [index, ...rest] = k.slice(prefix.length).split(SEP)
    const i = Number(index)
    if (i !== at) raw[prefix + [i > at ? i - 1 : i, ...rest].join(SEP)] = text
  }
  return { ...doc, values: setAt(doc.values, sec.path, list.filter((_, i) => i !== at)) as Record<string, unknown>, raw }
}

/** An item marked removed put back. */
export function restoreItem(doc: Doc, col: Col): Doc {
  const key = pathKey(col.path)
  return { ...doc, removed: doc.removed.filter(k => k !== key) }
}

// ── what the form says about itself ──────────────────────────────────────────

export type Change = {
  sec: Section
  col: Col
  /** The cell, for a value that changed or was dropped; none for a whole item */
  row?: Row
  what: 'new' | 'removed' | 'set' | 'dropped'
}

/** Everything that differs from what is compared: changed and dropped values, new and removed items (each one change, whatever it holds). */
export function changes(secs: Section[]): Change[] {
  const out: Change[] = []
  for (const sec of secs) {
    if (sec.fresh) continue
    for (const col of sec.cols) {
      if (col.state !== 'same') {
        out.push({ sec, col, what: col.state })
        continue
      }
      for (const row of sec.rows) {
        if (cellChanged(sec, col, row)) out.push({ sec, col, row, what: 'set' })
        else if (droppedValue(sec, col, row) !== undefined) out.push({ sec, col, row, what: 'dropped' })
      }
    }
  }
  return out
}

/** Whether a row shows while only the changes do. */
export function rowChanged(sec: Section, row: Row): boolean {
  return sec.cols.some(col => col.state === 'same'
    ? cellChanged(sec, col, row) || droppedValue(sec, col, row) !== undefined
    : !sec.fresh && (row.key === sec.keyRow || (col.state === 'new' && !isBlank(col.value[row.key]))))
}

/**
 * What stops the form from being sent, by `cellKey`: text that is no value, and what must be filled in (`required`)
 * in everything that is sent: the form's own params, each item of a list, an object once it is there.
 */
export function problems(secs: Section[], doc: Doc): Record<string, string> {
  const out: Record<string, string> = {}
  for (const sec of secs) for (const col of sec.cols) {
    if (col.state === 'removed') continue
    for (const row of sec.rows) {
      const f = cellField(sec, col, row)
      if (!f) continue
      const key = cellKey(col, row)
      const raw = doc.raw[key]
      const parsed = raw === undefined ? null : parseText(f, raw)
      if (parsed && !parsed.ok) out[key] = parsed.error
      else if (col.sent && f.required && f.default === undefined && isBlank(col.value[row.key])) out[key] = 'required'
    }
  }
  return out
}

/** A search is answered when each of its words starts a word of the text. */
export function found(query: string, ...text: string[]): boolean {
  const hay = text.join(' ').toLowerCase().split(/[^a-z0-9]+/)
  return query.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean).every(w => hay.some(x => x.startsWith(w)))
}

/** A row is found by its group, its name, its description and its values. */
export function rowFound(sec: Section, row: Row, query: string): boolean {
  const cells = sec.cols.map(col => ({ col, f: cellField(sec, col, row) })).filter(c => c.f)
  return found(query, sec.title, row.key, cells[0]?.f?.description ?? '', ...cells.map(c => showValue(c.f!, isBlank(c.col.value[row.key]) ? c.f!.default : c.col.value[row.key])))
}

/** Whether a row of a long section shows while it is folded: something is set on it, must be, or is wrong. */
export function rowSet(sec: Section, row: Row, doc: Doc, issues: Issues = {}): boolean {
  if (row.key === sec.keyRow || row.tag) return true
  return sec.cols.some(col => {
    const f = cellField(sec, col, row)
    if (!f) return droppedValue(sec, col, row) !== undefined
    if (col.state === 'removed') return false
    return (f.required && f.default === undefined) || cellKey(col, row) in doc.raw || !!cellIssue(issues, col, f)
      || cellChanged(sec, col, row) || differs(f, col.value[row.key], undefined)
  })
}

/** The issues with `loc` at `path` or below it taken out: the cell they were on was edited. */
export function withoutIssues(issues: Issues, path: string | null): Issues {
  if (path === null || !Object.keys(issues).some(p => p === path || p.startsWith(`${path}.`))) return issues
  return Object.fromEntries(Object.entries(issues).filter(([p]) => p !== path && !p.startsWith(`${path}.`)))
}

/** What the line at the foot of a form says about the param one is on. */
export type Help = {
  name: string
  /** The item of a list it is in: its number and what names it */
  item: string
  about: string
  /** Its default, and what a value looks like */
  facts: string
  /** Set when a field took the focus: which one. A phone shows the line under that field instead of at the foot. */
  at?: string
}

// ── undo ─────────────────────────────────────────────────────────────────────

/** The states a form went through, last first to take back. A state is never changed in place, so keeping it is enough. */
export class Undo<T> {
  private past: T[] = []

  /** Before a change: `state` is where taking it back leads. */
  step(state: T) {
    if (this.past[this.past.length - 1] !== state) this.past.push(state)
  }

  /** The last state that differs from `current`; undefined when there is none. */
  back(current: T): T | undefined {
    const now = canonical(current)
    while (this.past.length) {
      const state = this.past.pop() as T
      if (canonical(state) !== now) return state
    }
    return undefined
  }
}
