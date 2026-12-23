import type {
  FieldType, FormField, FormUnion, FormVariant, MarketFieldType, Process, RestartPolicy,
  SchemaProperty, SchemaVariant,
} from './types'
import { ACCOUNT_ID_FORMAT, EXCHANGE_ID_FORMAT, MARKET_ID_FORMAT, MARKET_SPEC_FORMAT } from './markets'
import { ASSET_ID_FORMAT } from './assets'

// ── time ─────────────────────────────────────────────────────────────────────

// One formatter each, made once: `toLocaleTimeString` builds one per call, which is the larger part of rendering a long list.
const CLOCK = new Intl.DateTimeFormat('en', { hour: 'numeric', minute: 'numeric', second: 'numeric', hour12: false })
const DAY = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric' })

export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  const time = CLOCK.format(d)
  if (d.toDateString() === new Date().toDateString()) return time
  return `${DAY.format(d)} ${time}`
}

export function fmtLogTs(iso: string): string {
  return CLOCK.format(new Date(iso))
}

/** `42s`, `3m 5s`, `2h 10m` or `3d 4h`. */
export function fmtSeconds(total: number): string {
  const s = Math.max(0, Math.floor(total))
  const pair = (big: number, bigUnit: string, small: number, smallUnit: string) =>
    small ? `${big}${bigUnit} ${small}${smallUnit}` : `${big}${bigUnit}`
  if (s < 60) return `${s}s`
  if (s < 3600) return pair(Math.floor(s / 60), 'm', s % 60, 's')
  if (s < 86400) return pair(Math.floor(s / 3600), 'h', Math.floor((s % 3600) / 60), 'm')
  return pair(Math.floor(s / 86400), 'd', Math.floor((s % 86400) / 3600), 'h')
}

export function uptime(iso: string | null | undefined): string {
  if (!iso) return '—'
  return fmtSeconds((Date.now() - new Date(iso).getTime()) / 1000)
}

// ── text ─────────────────────────────────────────────────────────────────────

const ISO_DURATION = /^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$/

/** A pydantic `timedelta` (`PT1M30S`) as `1m 30s`; anything else unchanged. */
export function fmtIsoDuration(v: string): string {
  const m = ISO_DURATION.exec(v)
  if (!m || v === 'P' || v.endsWith('T')) return v
  const [d, h, min, sec] = m.slice(1).map((x) => Number(x ?? 0))
  const total = d * 86400 + h * 3600 + min * 60 + sec
  return total < 60 && !Number.isInteger(total) ? `${total}s` : fmtSeconds(total)
}

export function fmtValue(v: unknown): string {
  if (v === undefined || v === null) return 'None'
  if (typeof v === 'string') return v
  try {
    return JSON.stringify(v)
  } catch {
    return String(v)
  }
}

// ── schema → form fields ─────────────────────────────────────────────────────

const TYPE_LABEL: Partial<Record<FieldType, string>> = {
  string: 'str', number: 'float', integer: 'int', boolean: 'bool', 'market-spec': 'market spec',
}

export function typeLabel(t: FieldType): string {
  return TYPE_LABEL[t] ?? t
}

/** A nested model's field: its `fields` are the model's. */
export function isNested(f: Pick<FormField, 'type' | 'fields'>): f is Pick<FormField, 'type'> & { fields: FormField[] } {
  return !!f.fields && f.type === 'object'
}

/** A list of objects' field: its `fields` are each item's. */
export function isObjectList(f: Pick<FormField, 'type' | 'fields'>): f is Pick<FormField, 'type'> & { fields: FormField[] } {
  return !!f.fields && f.type === 'array'
}

/** A tagged union's field, or a list of them: `union` gives the variants. */
export function isUnion(f: Pick<FormField, 'union'>): f is Pick<FormField, 'union'> & { union: FormUnion } {
  return !!f.union
}

/** A field with inputs of its own further down: a nested object, a tagged union or a list of either. */
export function isGroup(f: Pick<FormField, 'fields' | 'union'>): boolean {
  return !!f.fields || !!f.union
}

/**
 * `array[market]` for a list of markets, `array[object]` for a list of objects, `decimal` for
 * a decimal, else the type's label.
 */
export function fieldLabel(f: Pick<FormField, 'type' | 'item' | 'fields' | 'union' | 'decimal'>): string {
  if (f.decimal) return 'decimal'
  const item = f.item ?? (isGroup(f) && f.type === 'array' ? 'object' : undefined)
  return item ? `${typeLabel(f.type)}[${typeLabel(item)}]` : typeLabel(f.type)
}

type Defs = Record<string, SchemaVariant>

/** A schema with a local `$ref` replaced by its definition. */
function resolve(variant: SchemaVariant, defs: Defs): SchemaVariant {
  const name = variant.$ref?.match(/^#\/\$defs\/(.+)$/)?.[1]
  return name !== undefined ? defs[name] ?? variant : variant
}

/** A param's schema and its `anyOf` alternatives, with `$ref`s resolved. */
function variants(prop: SchemaProperty, defs: Defs): SchemaVariant[] {
  return [prop, ...(prop.anyOf ?? [])].map(v => resolve(v, defs))
}

const MARKET_FORMATS: [string, MarketFieldType][] = [
  [ACCOUNT_ID_FORMAT, 'account'],
  [EXCHANGE_ID_FORMAT, 'exchange'],
  [MARKET_ID_FORMAT, 'market'],
  [MARKET_SPEC_FORMAT, 'market-spec'],
]

/**
 * The picker a param needs (optionally nullable): `AccountId`, `ExchangeId`, `MarketId` or
 * `MarketSpec`, by the `format` of its schema.
 */
export function marketFieldType(prop: SchemaProperty, defs: Defs = {}): MarketFieldType | null {
  const formats = new Set(variants(prop, defs).map(v => v.format))
  return MARKET_FORMATS.find(([format]) => formats.has(format))?.[1] ?? null
}

/**
 * For a list, set or dict of market params (optionally nullable), the type of each item
 * or value; dict keys stay plain text.
 */
export function marketItemType(prop: SchemaProperty, defs: Defs = {}): MarketFieldType | null {
  for (const v of variants(prop, defs)) {
    const item = v.type === 'array' ? v.items
      : v.type === 'object' && typeof v.additionalProperties === 'object' ? v.additionalProperties
      : undefined
    const type = item && marketFieldType(item, defs)
    if (type) return type
  }
  return null
}

const KNOWN_TYPES: ReadonlySet<string> = new Set(['string', 'number', 'integer', 'boolean', 'array', 'object'])

function asFieldType(t: string | undefined): FieldType {
  return t !== undefined && KNOWN_TYPES.has(t) ? t as FieldType : 'string'
}

/** The non-null alternatives of a param, with `$ref`s resolved. */
function nonNull(prop: SchemaProperty, defs: Defs): SchemaVariant[] {
  return (prop.anyOf ? prop.anyOf.map(v => resolve(v, defs)) : [resolve(prop, defs)]).filter(v => v.type !== 'null')
}

/** An `AssetId` param (optionally nullable), by the `format` of its schema. */
export function isAssetField(prop: SchemaProperty, defs: Defs = {}): boolean {
  return variants(prop, defs).some(v => v.format === ASSET_ID_FORMAT)
}

export function effectiveType(prop: SchemaProperty, defs: Defs = {}): FieldType {
  const market = marketFieldType(prop, defs)
  if (market) return market
  if (isAssetField(prop, defs)) return 'asset'
  if (prop.enum) return 'enum'
  if (!prop.type && unionIn(prop, defs)) return 'object'
  if (prop.type) return asFieldType(prop.type)
  if (prop.$ref) return asFieldType(resolve(prop, defs).type)
  if (prop.anyOf) {
    const alts = nonNull(prop, defs)
    if (alts.some(s => s.enum)) return 'enum'
    if (alts.length === 1) return asFieldType(alts[0].type)
    const num = alts.find(s => s.type === 'number' || s.type === 'integer')
    return asFieldType(num?.type ?? alts[0]?.type)
  }
  return 'string'
}

export function effectiveEnum(prop: SchemaProperty): unknown[] {
  if (prop.enum) return prop.enum
  if (prop.anyOf) return prop.anyOf.flatMap(s => s.enum ?? [])
  return []
}

/** How deep objects nest in the form; deeper (e.g. self-referencing) ones are edited as JSON. */
const MAX_DEPTH = 4

type ObjectSchema = Pick<SchemaVariant, 'properties' | 'required'>

/**
 * A decimal (optionally nullable): a number or a string, as pydantic gives a `Decimal`. A
 * `float | str` has the same schema (pydantic puts no `pattern` on a Decimal's string by
 * default); a number default tells it apart, since pydantic writes a Decimal's as a string.
 */
export function isDecimal(prop: SchemaProperty, defs: Defs = {}): boolean {
  const alts = nonNull(prop, defs)
  const types = new Set(alts.map(v => v.type))
  return alts.length === 2 && types.has('number') && types.has('string') && alts.every(v => !v.enum && !v.format)
    && typeof prop.default !== 'number'
}

/** What a text value looks like, from its schema's `pattern` or (non-market) `format`. */
export function textHint(prop: SchemaProperty, defs: Defs = {}): string | undefined {
  for (const v of nonNull(prop, defs)) {
    if (v.type !== 'string') continue
    if (v.pattern) return v.pattern
    if (v.format) return v.format
  }
  return undefined
}

/**
 * The form fields of an object schema's properties: nested objects, tagged unions and lists of
 * either included.
 */
export function schemaFields(schema: ObjectSchema, defs: Defs = {}, depth = 0): FormField[] {
  const required = new Set(schema.required ?? [])
  return Object.entries(schema.properties ?? {}).map(([key, def]) => {
    const type = effectiveType(def, defs)
    const item = marketItemType(def, defs)
    const market = !!item || !!marketFieldType(def, defs)
    const fields = market ? null : objectItemFields(def, defs, depth) ?? objectFields(def, defs, depth)
    const union = market || fields ? null : unionItems(def, defs, depth) ?? unionField(def, defs, depth)
    const decimal = type === 'number' && isDecimal(def, defs)
    const json = !item && !fields && !union && (type === 'object' || type === 'array')
    const hint = type === 'string' ? textHint(def, defs) : undefined
    const itemTitle = fields && type === 'array' ? itemModelTitle(def, defs) : undefined
    return {
      key,
      title: def.title ?? key,
      description: def.description,
      type,
      item: item ?? undefined,
      fields: fields ?? undefined,
      itemTitle,
      union: union ?? undefined,
      decimal: decimal || undefined,
      json: json || undefined,
      hint,
      enum: effectiveEnum(def),
      default: def.default,
      required: required.has(key),
    }
  })
}

/** For a list of objects, the name of each item's model (`ListenMarket`); undefined when it has none. */
function itemModelTitle(prop: SchemaProperty, defs: Defs): string | undefined {
  for (const v of variants(prop, defs)) {
    const item = v.type === 'array' && v.items ? resolve(v.items, defs) : undefined
    if (item?.properties && item.title) return item.title
  }
  return undefined
}

/**
 * For a list of objects (optionally nullable), the fields of each item; null for anything
 * else, including lists of market params, which `marketItemType` covers.
 */
export function objectItemFields(prop: SchemaProperty, defs: Defs = {}, depth = 0): FormField[] | null {
  if (depth < MAX_DEPTH) {
    for (const v of variants(prop, defs)) {
      const item = v.type === 'array' && v.items ? resolve(v.items, defs) : undefined
      if (item?.properties && !marketFieldType(item, defs)) return schemaFields(item, defs, depth + 1)
    }
  }
  return null
}

/**
 * For a nested model (optionally nullable), its fields; null for anything else, including a
 * `MarketSpec` (it has its picker) and a free dict (edited as JSON).
 */
export function objectFields(prop: SchemaProperty, defs: Defs = {}, depth = 0): FormField[] | null {
  if (depth < MAX_DEPTH) {
    for (const v of nonNull(prop, defs)) {
      if (v.type === 'object' && v.properties && !marketFieldType(v, defs)) return schemaFields(v, defs, depth + 1)
    }
  }
  return null
}

/** The one value a tag property allows: its `const`, or an `enum` of one. */
function tagValue(prop: SchemaProperty | undefined): unknown {
  if (!prop) return undefined
  if (prop.const !== undefined) return prop.const
  return prop.enum?.length === 1 ? prop.enum[0] : undefined
}

/**
 * The variants of a union of models told apart by a tag: a pydantic discriminated union
 * (`oneOf` with a `discriminator`), or an `anyOf` of models (`None` aside) that share a property
 * with a different constant in each. Null for anything else.
 */
function unionOf(schema: SchemaVariant, defs: Defs, depth: number): FormUnion | null {
  const alts = (schema.oneOf ?? schema.anyOf)?.map(v => resolve(v, defs)).filter(v => v.type !== 'null')
  if (!alts || alts.length < 2 || !alts.every(v => v.properties && !marketFieldType(v, defs))) return null
  const discriminated = !!schema.discriminator
  const tag = schema.discriminator?.propertyName
    ?? Object.keys(alts[0].properties ?? {}).find(k => alts.every(v => typeof tagValue(v.properties?.[k]) === 'string'))
  if (tag === undefined) return null
  const variants: FormVariant[] = []
  for (const v of alts) {
    const value = tagValue(v.properties?.[tag])
    if (typeof value !== 'string' || variants.some(x => x.value === value)) return null
    const { [tag]: _, ...properties } = v.properties ?? {}
    const title = v.title ?? value
    variants.push({
      value,
      title,
      description: v.description,
      fields: schemaFields({ properties, required: v.required?.filter(k => k !== tag) }, defs, depth + 1),
      loc: discriminated ? value : title,
    })
  }
  return { tag, variants }
}

/** A tagged union of models, optionally nullable; null for anything else. */
function unionIn(prop: SchemaVariant, defs: Defs, depth = 0): FormUnion | null {
  if (depth >= MAX_DEPTH) return null
  return unionOf(resolve(prop, defs), defs, depth) ?? nonNull(prop, defs).map(v => unionOf(v, defs, depth)).find(u => u) ?? null
}

/** For a tagged union of models (optionally nullable), its variants; null for anything else. */
export function unionField(prop: SchemaProperty, defs: Defs = {}, depth = 0): FormUnion | null {
  return unionIn(prop, defs, depth)
}

/** For a list of a tagged union of models (optionally nullable), each item's variants; null for anything else. */
export function unionItems(prop: SchemaProperty, defs: Defs = {}, depth = 0): FormUnion | null {
  for (const v of variants(prop, defs)) {
    const union = v.type === 'array' && v.items ? unionIn(v.items, defs, depth) : null
    if (union) return union
  }
  return null
}

/** The variant an object is, by its tag; undefined for one without a known tag. */
export function variantOf(union: FormUnion, value: unknown): FormVariant | undefined {
  return isRecord(value) ? union.variants.find(v => v.value === value[union.tag]) : undefined
}

/**
 * An object switched to the variant tagged `value`: the tag set first, the fields the two
 * variants share kept, the old variant's own fields dropped; keys neither covers are kept.
 * A shared nested object goes the same way, so a maker's `params` keeps only what the new
 * variant's `params` model has too (`keep_pnl` goes when a market-maker turns dYdX).
 */
export function switchVariant(union: FormUnion, item: unknown, value: string): Record<string, unknown> {
  const record = isRecord(item) ? item : {}
  const { [union.tag]: _, ...rest } = record
  const to = union.variants.find(v => v.value === value)
  return { [union.tag]: value, ...carryOver(rest, variantOf(union, record)?.fields ?? [], to?.fields ?? []) }
}

/** An object's values moved from one model's fields to another's: see `switchVariant`. */
function carryOver(record: Record<string, unknown>, from: FormField[], to: FormField[]): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(record)) {
    const a = from.find(f => f.key === k)
    const b = to.find(f => f.key === k)
    if (a && !b) continue
    out[k] = a && b && isNested(a) && isNested(b) && isRecord(v) ? carryOver(v, a.fields, b.fields) : v
  }
  return out
}

/** The form fields of a process's params, or a stack kind's. */
export function formFields(proc: Pick<Process, 'schema'> | null | undefined): FormField[] {
  if (!proc?.schema?.properties) return []
  return schemaFields(proc.schema, proc.schema.$defs ?? {})
}

// ── lists of objects ─────────────────────────────────────────────────────────

/** An empty input: nothing to send. */
export function isBlank(v: unknown): boolean {
  return v === '' || v === null || v === undefined
}

export function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v)
}

/**
 * The items of a list of objects to send: all but the empty objects and blank items. With a
 * tagged union's `tag`, an object with nothing but its tag is empty too.
 */
export function listItems(items: unknown[], tag?: string): unknown[] {
  return items.filter(x => isRecord(x) ? Object.keys(x).some(k => k !== tag) : !isBlank(x))
}

// ── values to send ──────────────────────────────────────────────────────────

/** JSON with object keys sorted: equal for equal values, whatever their key order. */
export function canonical(v: unknown): string {
  return JSON.stringify(v ?? null, (_, x) => isRecord(x)
    ? Object.fromEntries(Object.keys(x).sort().map(k => [k, x[k]]))
    : x)
}

/**
 * A nested object's fields, each defaulting to its value in the object's own default where
 * that sets it: what a blank input stands for in a form that sends `pruneValues`
 * (`quote: Quote = Quote(spread_bps=20)` shows 20).
 */
export function nestedFields(f: FormField): FormField[] {
  const d = f.default
  const fields = f.fields ?? []
  return isRecord(d) ? fields.map(s => s.key in d ? { ...s, default: d[s.key] } : s) : fields
}

/** A nested object's values over its default: blank inputs take the default's, nested objects too. */
function overDefault(values: Record<string, unknown>, fields: FormField[], base: unknown): Record<string, unknown> {
  const out: Record<string, unknown> = isRecord(base) ? { ...base } : {}
  for (const [key, v] of Object.entries(values)) {
    if (isBlank(v)) continue
    const f = fields.find(s => s.key === key)
    out[key] = f && isNested(f) && isRecord(v) && isRecord(out[key]) ? overDefault(v, f.fields, out[key]) : v
  }
  return out
}

/**
 * The values of an object's `fields` to send: blank ones and ones equal to their default left
 * out, in nested objects and in each item of a list of objects too, so what isn't set keeps
 * following its default. Keys no field covers are kept as they are. A nested object's blank
 * inputs stand for the values of the field's default (`nestedFields`): it is left out when it
 * comes to that default, and otherwise sent in full but for what equals the model's own
 * defaults (which the engine fills in), so `{}` when it is all those.
 */
export function pruneValues(values: Record<string, unknown>, fields: FormField[]): Record<string, unknown> {
  const byKey = new Map(fields.map(f => [f.key, f]))
  const out: Record<string, unknown> = {}
  for (const [key, raw] of Object.entries(values)) {
    const f = byKey.get(key)
    if (!f) {
      if (!isBlank(raw)) out[key] = raw
      continue
    }
    let v = raw
    if (isNested(f) && isRecord(v)) {
      v = pruneValues(overDefault(v, f.fields, f.default), f.fields)
      if (isRecord(f.default) && canonical(v) === canonical(pruneValues(f.default, f.fields))) continue
      if (f.default === undefined && !f.required && Object.keys(v as object).length === 0) continue
      out[key] = v
      continue
    }
    if (isUnion(f) && f.type === 'object' && isRecord(v)) v = pruneVariant(f.union, v)
    if (isUnion(f) && f.type === 'array' && Array.isArray(v)) {
      const union = f.union
      v = v.map(x => pruneVariant(union, x))
    }
    if (isObjectList(f) && Array.isArray(v)) {
      const fields = f.fields
      v = v.map(x => isRecord(x) ? pruneValues(x, fields) : x)
    }
    if (isBlank(v)) continue
    if (!f.required && f.default !== undefined && canonical(v) === canonical(f.default)) continue
    out[key] = v
  }
  return out
}

/**
 * A tagged union's value to send: its variant's fields pruned as `pruneValues` does, the tag
 * kept; one of no known variant as it is.
 */
function pruneVariant(union: FormUnion, item: unknown): unknown {
  const variant = variantOf(union, item)
  return variant && isRecord(item) ? { [union.tag]: variant.value, ...pruneValues(item, variant.fields) } : item
}

// ── issues by `loc` path ─────────────────────────────────────────────────────

/** Validation issues by path: `loc` joined with dots, e.g. `makers.0.quote.size`. */
export type Issues = Record<string, string>

/** A pydantic `loc` as a path: `['makers', 0, 'size']` is `makers.0.size`. */
export function locPath(loc: readonly unknown[]): string {
  return loc.map(String).join('.')
}

/** A path in words: `makers.0.size` is `makers → item 1 → size`. */
export function pathWords(path: string): string {
  return path.split('.').map(p => /^\d+$/.test(p) ? `item ${Number(p) + 1}` : p).join(' → ')
}

/** Pydantic issues (`[{loc, msg}]`) by path; several at one path are joined. */
export function issuesByPath(errors: unknown): Issues {
  const out: Issues = {}
  if (!Array.isArray(errors)) return out
  for (const e of errors as { loc?: unknown[], msg?: string }[]) {
    const path = locPath(e.loc ?? [])
    // Without the prefix pydantic puts before a validator's own words.
    const msg = (e.msg ?? 'invalid').replace(/^(Value|Assertion) error, (?=.)/, '')
    out[path] = out[path] ? `${out[path]}; ${msg}` : msg
  }
  return out
}

/** Issues the engine found in the request as a whole (`body.params.depth`), by their path in the params, as those it finds in the params are. */
export function paramIssues(issues: Issues): Issues {
  return Object.fromEntries(Object.entries(issues).map(([path, msg]) => [path.replace(/^body\.params(\.|$)/, ''), msg]))
}

/**
 * Whether the field at `path` shows the issue at `p`: a group (a nested object or a list of
 * objects) only the one about itself, its inputs show theirs; one input also any below it,
 * since it has nothing further down to show them on.
 */
function showsIssue(f: FormField, path: string, p: string): boolean {
  if (p === path) return true
  if (isGroup(f)) return f.type === 'object' && !!f.union?.variants.some(v => p === `${path}.${v.loc}`)
  return p.startsWith(`${path}.`)
}

/** The `loc` path of an object's fields: under its variant's `loc` for a tagged union's; null for no variant yet. */
export function variantPath(union: FormUnion | null | undefined, path: string | null, value: unknown): string | null {
  if (!union || path === null) return path
  const variant = variantOf(union, value)
  return variant ? (path ? `${path}.${variant.loc}` : variant.loc) : null
}

/** The issue an object (an item of a list, or a tagged union) shows about itself, at its path or its variant's. */
export function ownIssue(issues: Issues, path: string | null, union: FormUnion | null | undefined, value: unknown): string | undefined {
  if (path === null) return undefined
  const at = variantPath(union, path, value)
  const found = [issues[path], at !== path && at !== null ? issues[at] : undefined].filter(Boolean)
  return found.length ? found.join('; ') : undefined
}

/** The issue a field shows at `path` (`market → multiplier: ...` for one below an input). */
export function fieldIssue(issues: Issues, path: string, f: FormField): string | undefined {
  const found = Object.entries(issues)
    .filter(([p]) => showsIssue(f, path, p))
    .map(([p, msg]) => p === path || isGroup(f) ? msg : `${pathWords(p.slice(path.length + 1))}: ${msg}`)
  return found.length ? found.join('; ') : undefined
}

/**
 * The issues no field of the form shows (an unknown key, say), for `values` edited with
 * `fields` at `prefix`; lists of objects are walked by their items in `values`.
 */
export function strayIssues(issues: Issues, fields: FormField[], values: unknown, prefix = ''): Issues {
  const paths = Object.keys(issues)
  if (!paths.length) return {}
  const shown = new Set<string>()
  /** A tagged union's object at `path`: its own issues and its variant's fields'. */
  const walkVariant = (union: FormUnion, item: unknown, path: string) => {
    const variant = variantOf(union, item)
    if (!variant) return
    const at = `${path}.${variant.loc}`
    shown.add(at)
    walk(variant.fields, item, at)
    // A union that isn't discriminated has issues for every variant the value didn't match.
    for (const v of union.variants) {
      if (v.loc === variant.loc) continue
      for (const p of paths) if (p === `${path}.${v.loc}` || p.startsWith(`${path}.${v.loc}.`)) shown.add(p)
    }
  }
  const walk = (fs: FormField[], vals: unknown, at: string) => {
    const record = isRecord(vals) ? vals : {}
    for (const f of fs) {
      const path = at ? `${at}.${f.key}` : f.key
      for (const p of paths) if (showsIssue(f, path, p)) shown.add(p)
      const v = record[f.key]
      if (isNested(f)) walk(f.fields, v, path)
      else if (isUnion(f) && f.type === 'object') walkVariant(f.union, v, path)
      else if (isGroup(f) && Array.isArray(v)) {
        v.forEach((item, i) => {
          shown.add(`${path}.${i}`)
          // An item that isn't an object is shown as it is, with no inputs for issues below it.
          if (!isRecord(item)) return
          if (f.union) walkVariant(f.union, item, `${path}.${i}`)
          else if (f.fields) walk(f.fields, item, `${path}.${i}`)
        })
      }
    }
  }
  walk(fields, values, prefix)
  return Object.fromEntries(Object.entries(issues).filter(([p]) => !shown.has(p)))
}

export function initialValues(proc: Process | null | undefined): Record<string, unknown> {
  const vals: Record<string, unknown> = {}
  for (const f of formFields(proc)) {
    if (f.default !== undefined) vals[f.key] = f.default
    else if (f.type === 'boolean') vals[f.key] = false
    else if (f.type === 'number' || f.type === 'integer') vals[f.key] = null
    else vals[f.key] = ''
  }
  return vals
}

// ── labels ───────────────────────────────────────────────────────────────────

/** Words a label keeps in capitals. */
const ACRONYMS: Record<string, string> = { pnl: 'PnL', ttl: 'TTL', id: 'ID', usd: 'USD', rpc: 'RPC', api: 'API', url: 'URL' }

/** Units a field's key ends with: shown apart from its label, muted. */
const UNITS: [RegExp, string, string][] = [
  [/_bps$/, 'bps', 'basis points'],
  [/_notional$/, 'USD', 'notional, in USD'],
  [/_seconds$/, 's', 'seconds'],
]

/** The unit of a number field, by its key (`long_edge_bps` is in bps); undefined for none known. */
export function fieldUnit(f: Pick<FormField, 'key' | 'type'>): { unit: string, title: string } | undefined {
  if (f.type !== 'number' && f.type !== 'integer') return undefined
  const u = UNITS.find(([re]) => re.test(f.key))
  return u ? { unit: u[1], title: u[2] } : undefined
}

function sentence(words: string[]): string {
  return words.map((w, i) => ACRONYMS[w.toLowerCase()] ?? (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1).toLowerCase() : w.toLowerCase())).join(' ')
}

/**
 * A field's label: its title in sentence case (`Max order notional`), without the unit its
 * `fieldUnit` already says (`Long edge`, of `long_edge_bps`). A title the schema's author
 * wrote (not the one made from the key) is kept as it is.
 */
export function labelText(f: Pick<FormField, 'key' | 'title' | 'type'>): string {
  const words = f.key.split('_').filter(Boolean)
  const auto = words.map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ')
  if (f.title !== auto && f.title !== f.key) return f.title
  const unit = fieldUnit(f)
  const shown = unit && unit.unit !== 'USD' && words.length > 1 ? words.slice(0, -1) : words
  return sentence(shown)
}

/** An enum value as a label: `cancel_place` reads "cancel place". */
export function optionLabel(v: unknown): string {
  return String(v).replace(/_/g, ' ')
}

/** Names written their own way. */
const BRANDS: Record<string, string> = { dydx: 'dYdX' }

/**
 * The name shown for an id (a process, a stack kind): `dydx-market-maker` reads "dYdX market
 * maker", `hl-maker` "HL maker" (a first word of one or two letters is an abbreviation).
 */
export function displayName(id: string): string {
  const words = id.split(/[-_]+/).filter(Boolean)
  if (!words.length) return id
  return words.map((w, i) => {
    const l = w.toLowerCase()
    if (BRANDS[l]) return BRANDS[l]
    if (ACRONYMS[l]) return ACRONYMS[l]
    if (i === 0 && words.length > 1 && l.length <= 2) return l.toUpperCase()
    return i === 0 ? l.charAt(0).toUpperCase() + l.slice(1) : l
  }).join(' ')
}

/** What the schema says a blank stands for, in the words of who fills the form in. */
function plainly(text: string): string {
  if (/^the sdk's$/i.test(text)) return 'account default'
  if (/^left as it is$/i.test(text)) return 'unchanged'
  const owner = /^the (.+)'s$/i.exec(text)
  return owner ? `same as ${owner[1]}` : text
}

/**
 * What a blank input stands for when the default is None: the description's `(None: unlimited)`
 * says "unlimited", `(None: the hedger's)` "same as hedger"; undefined when it doesn't say.
 */
export function noneText(f: Pick<FormField, 'description' | 'default' | 'required'>): string | undefined {
  if (f.required || f.default != null) return undefined
  const m = /\(None: ([^)]+)\)/.exec(f.description ?? '')
  return m ? plainly(m[1].trim()) : undefined
}

/** A description in parts, its `code` spans told apart, so the backticks aren't shown. */
export function codeSpans(text: string): { text: string, code: boolean }[] {
  return text.split('`').map((t, i) => ({ text: t, code: i % 2 === 1 })).filter(p => p.text)
}

/**
 * A restart policy as a sentence: "Restarts on error after 1s, doubling up to 30s; 5 attempts
 * at most."
 */
export function restartSentence(r: RestartPolicy): string {
  if (r.on === 'never') return 'Never restarts.'
  let s = r.on === 'error' ? 'Restarts on error' : 'Always restarts'
  if (r.delay) {
    s += ` after ${fmtSeconds(r.delay)}`
    if (r.backoff > 1) {
      s += r.backoff === 2 ? ', doubling' : `, ×${r.backoff} each time`
      if (r.max_delay !== null) s += ` up to ${fmtSeconds(r.max_delay)}`
    }
  }
  const caps = [
    ...(r.max_attempts !== null ? [`${r.max_attempts} attempts at most`] : []),
    ...(r.limit ? [`at most ${r.limit.max_restarts} per ${fmtSeconds(r.limit.within)}`] : []),
  ]
  return `${s}${caps.length ? `; ${caps.join(', ')}` : ''}.`
}

/** Whether a value is set to something other than the field's default (a blank one isn't). */
export function isSet(f: Pick<FormField, 'default'>, v: unknown): boolean {
  if (isBlank(v)) return false
  if (isRecord(v) && Object.keys(v).length === 0) return false
  if (Array.isArray(v) && v.length === 0) return false
  if (f.default === undefined || f.default === null) return true
  if (typeof v !== 'object' && typeof f.default !== 'object') return String(v) !== String(f.default)
  return canonical(v) !== canonical(f.default)
}
