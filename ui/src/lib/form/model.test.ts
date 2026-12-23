// The parameter form as data: what each edit does to the values that are sent, where the engine's issues land, and
// what counts as a change. The cases are the ones the form's inputs were tested with before it became tables.
import { describe, expect, it } from 'vitest'
import type { FormField, Process, ProcessSchema } from '$lib/types'
import { formFields } from '$lib/utils'
import type { Issues } from '$lib/utils'
import hedgerSchema from '$lib/fixtures/hedger-schema.json'
import formsSchema from '$lib/fixtures/forms-schema.json'
import stackKinds from '$lib/fixtures/stack-kinds.json'
import groupSchema from '$lib/fixtures/market-group-schema.json'
import {
  FOLD_AFTER, Undo, addItem, cellChanged, cellField, cellIssue, cellKey, changes, copyOf, droppedValue, found, newDoc, pathKey, problems,
  putBack, removeItem, restoreItem, rowFound, rowSet, sections, setCell, setRaw, tidy, withoutIssues,
} from './model'
import type { Doc, FormOpts, Path } from './model'

const fieldsOf = (schema: unknown) => formFields({ schema: schema as ProcessSchema } as Process)
const only = (schema: unknown, key: string) => fieldsOf(schema).filter(f => f.key === key)

/** A form over `values`: edits go through the same calls the tables make. */
function form(fields: FormField[], values: Record<string, unknown>, opts: FormOpts = {}) {
  let doc: Doc = newDoc(values)
  const secs = () => sections(fields, doc, opts)
  const sec = (path: Path) => {
    const s = secs().find(s => s.id === pathKey(path))
    if (!s) throw new Error(`no table ${path.join('.')}: ${secs().map(s => s.title).join(' | ')}`)
    return s
  }
  /** The table and the column of an object: a list item's table is its list's. */
  const at = (path: Path) => {
    for (const s of secs()) for (const col of s.cols) if (pathKey(col.path) === pathKey(path)) return { sec: s, col }
    throw new Error(`no column ${path.join('.')}`)
  }
  const cell = (path: Path, key: string) => {
    const { sec, col } = at(path)
    return { sec, col, row: sec.rows.find(r => r.key === key) ?? { key, tag: false } }
  }
  return {
    get doc() { return doc },
    secs, sec, at, cell,
    set(path: Path, key: string, value: unknown) {
      const c = cell(path, key)
      doc = setCell(doc, c.sec, c.col, c.row, value)
    },
    raw(path: Path, key: string, text: string) {
      const c = cell(path, key)
      doc = setRaw(doc, c.col, c.row, text)
    },
    back(path: Path, key: string) {
      const c = cell(path, key)
      doc = putBack(doc, c.sec, c.col, c.row)
    },
    add(path: Path, item?: Record<string, unknown>) { doc = addItem(doc, sec(path), item) },
    remove(path: Path) { doc = removeItem(doc, sec(path.slice(0, -1)), at(path).col) },
    restore(path: Path) { doc = restoreItem(doc, at(path).col) },
    field: (path: Path, key: string) => { const c = cell(path, key); return cellField(c.sec, c.col, c.row) },
    issue: (path: Path, key: string) => { const c = cell(path, key); const f = cellField(c.sec, c.col, c.row); return f ? cellIssue(opts.issues ?? {}, c.col, f) : undefined },
    changed: (path: Path, key: string) => { const c = cell(path, key); return cellChanged(c.sec, c.col, c.row) },
    problems: () => problems(secs(), doc),
    changes: () => changes(secs()).map(c => `${c.what} ${[...c.col.path, ...(c.row ? [c.row.key] : [])].join('.')}`),
    sent: () => tidy(doc.values, fields, doc.removed),
  }
}

describe('a list of objects', () => {
  const hedges = only(hedgerSchema, 'hedges')

  it('is one table: a row per param, a column per item, the market first', () => {
    const f = form(hedges, { hedges: [
      { market: { market: 'hl::BNB', multiplier: '1' }, max_long_notional: '5000' },
      { market: { market: 'aster:perp:BNBUSDT', multiplier: '1' } },
    ] })
    const table = f.sec(['hedges'])
    expect(table).toMatchObject({ title: 'hedges', list: true, keyRow: 'market' })
    expect(table.cols.map(c => c.head)).toEqual(['1', '2'])
    expect(table.rows.map(r => r.key)).toEqual(['market', 'max_long_notional', 'max_short_notional', 'max_order_notional', 'slippage'])
    expect(f.field(['hedges', 0], 'market')).toMatchObject({ type: 'market-spec', required: true })
  })

  it('edits a cell and keeps the others, unknown keys included', () => {
    const f = form(hedges, { hedges: [
      { market: { market: 'hl::BNB', multiplier: '1' }, slippage: '0.002', note: 'keep', max_short_notional: null },
    ] })
    // A key the schema does not have is a row of its own, edited as JSON.
    expect(f.sec(['hedges']).rows.at(-1)).toEqual({ key: 'note', tag: false })
    expect(f.field(['hedges', 0], 'note')?.json).toBe(true)
    f.set(['hedges', 0], 'max_long_notional', '5000')
    expect(f.sent().hedges).toEqual([
      { market: { market: 'hl::BNB', multiplier: '1' }, slippage: '0.002', note: 'keep', max_short_notional: null, max_long_notional: '5000' },
    ])
    // A cleared cell takes its key out, so the field follows its default.
    f.set(['hedges', 0], 'slippage', undefined)
    expect(f.sent().hedges).toEqual([
      { market: { market: 'hl::BNB', multiplier: '1' }, note: 'keep', max_short_notional: null, max_long_notional: '5000' },
    ])
    f.set(['hedges', 0], 'market', { market: 'hl::BNB', multiplier: '10' })
    expect(f.sent().hedges).toEqual([
      { market: { market: 'hl::BNB', multiplier: '10' }, note: 'keep', max_short_notional: null, max_long_notional: '5000' },
    ])
  })

  it('adds items, sent from the moment they are there, and removes them', () => {
    const f = form(hedges, { hedges: [{ market: { market: 'hl::BNB', multiplier: '1' } }] })
    f.add(['hedges'])
    expect(f.sec(['hedges']).cols).toHaveLength(2)
    // An added item is never dropped behind the reader's back: what it lacks is said on its cells.
    expect(f.sent().hedges).toEqual([{ market: { market: 'hl::BNB', multiplier: '1' } }, {}])
    expect(f.problems()).toEqual({ [pathKey(['hedges', 1, 'market'])]: 'required' })
    f.set(['hedges', 1], 'market', { market: 'aster:perp:BNBUSDT' })
    expect(f.sent().hedges).toEqual([
      { market: { market: 'hl::BNB', multiplier: '1' } },
      { market: { market: 'aster:perp:BNBUSDT' } },
    ])
    f.remove(['hedges', 0])
    expect(f.sec(['hedges']).cols).toHaveLength(1)
    expect(f.sent().hedges).toEqual([{ market: { market: 'aster:perp:BNBUSDT' } }])
  })

  it('duplicates an item as a new one, apart from the one it copies', () => {
    const f = form(hedges, { hedges: [{ market: { market: 'hl::BNB', multiplier: '1' }, slippage: '0.002' }] })
    f.add(['hedges'], copyOf(f.at(['hedges', 0]).col))
    f.set(['hedges', 1], 'slippage', '0.003')
    expect(f.sent().hedges).toEqual([
      { market: { market: 'hl::BNB', multiplier: '1' }, slippage: '0.002' },
      { market: { market: 'hl::BNB', multiplier: '1' }, slippage: '0.003' },
    ])
  })

  it('keeps an item that is not an object, sent as it is', () => {
    const f = form(hedges, { hedges: ['hl::BNB', { market: { market: 'aster:perp:BNBUSDT', multiplier: '1' } }] })
    expect(f.field(['hedges', 0], 'market')).toBeNull()
    f.set(['hedges', 1], 'slippage', '0.003')
    expect(f.sent().hedges).toEqual(['hl::BNB', { market: { market: 'aster:perp:BNBUSDT', multiplier: '1' }, slippage: '0.003' }])
    // It counts in the list as sent, so an issue on the second item is on the second column.
    expect(f.at(['hedges', 1]).col.own).toBe('hedges.1')
  })

  it('nests: a list in an item is a table of its own, named by where it is', () => {
    const f = form(only(formsSchema, 'baskets'), { baskets: [
      { name: 'a', legs: [{ spec: { market: 'hl::BTC', multiplier: '1' }, side: 'buy' }] },
    ] })
    expect(f.secs().map(s => s.title)).toEqual(['', 'baskets', 'baskets.1.legs'])
    expect(f.field(['baskets', 0, 'legs', 0], 'spec')?.type).toBe('market-spec')
    f.set(['baskets', 0, 'legs', 0], 'post_only', false)
    expect(f.sent().baskets).toEqual([
      { name: 'a', legs: [{ spec: { market: 'hl::BTC', multiplier: '1' }, side: 'buy', post_only: false }] },
    ])
  })

  it('shows on a new item what it lacks, and no issue of a top-level path its cells share', () => {
    const makers = formFields(stackKinds[0] as unknown as Process).filter(f => f.key === 'makers')
    const issues = { size: 'top-level', market: 'top-level' }
    const f = form(makers, { makers: [] }, { issues })
    f.add(['makers'])
    expect(f.sec(['makers']).cols).toHaveLength(1)
    expect(f.at(['makers', 0]).col).toMatchObject({ sent: true })
    expect(f.issue(['makers', 0], 'market')).toBeUndefined()
    expect(Object.values(f.problems()).every(p => p === 'required')).toBe(true)
    expect(Object.keys(f.problems()).length).toBeGreaterThan(0)
  })
})

describe('a nested object', () => {
  /** `quote: Quote = Quote(spread_bps=20)`, Quote's spread_bps defaulting to 10. */
  const quote = fieldsOf({
    $defs: { Quote: { type: 'object', properties: { spread_bps: { type: 'integer', default: 10 } } } },
    properties: { quote: { $ref: '#/$defs/Quote', default: { spread_bps: 20 } } },
  })

  it('stands for the model\'s default while blank, where the object is sent as it is', () => {
    expect(form(quote, {}).field(['quote'], 'spread_bps')?.default).toBe(10)
  })

  it('stands for the field\'s default where the form sends pruned values, which fill it in', () => {
    expect(form(quote, {}, { pruned: true }).field(['quote'], 'spread_bps')?.default).toBe(20)
  })

  it('is left out while nothing in it is set', () => {
    const f = form(quote, { quote: {} })
    expect(f.sent()).toEqual({})
    f.set(['quote'], 'spread_bps', 30)
    expect(f.sent()).toEqual({ quote: { spread_bps: 30 } })
  })
})

describe('a list of a tagged union', () => {
  const makers = only(groupSchema, 'makers')

  it('has a row that picks each item\'s variant, and only that variant\'s cells', () => {
    const f = form(makers, { makers: [
      { process: 'dydx-market-maker', market: 'dydx::BTC-USD', max_long_inflight_notional: '500' },
      { process: 'spread-maker', market: 'hl::BTC' },
    ] })
    const table = f.sec(['makers'])
    expect(table.rows.slice(0, 2)).toEqual([{ key: 'market', tag: false }, { key: 'process', tag: true }])
    expect(f.field(['makers', 0], 'process')).toMatchObject({ type: 'enum', enum: ['market-maker', 'dydx-market-maker', 'spread-maker'], required: true })
    expect(f.field(['makers', 0], 'max_long_inflight_notional')).not.toBeNull()
    expect(f.field(['makers', 0], 'order_notional')).toBeNull()
    expect(f.field(['makers', 1], 'order_notional')).not.toBeNull()
    // No row for a param of a variant no item is of.
    expect(table.rows.some(r => r.key === 'max_order_notional')).toBe(false)
  })

  it('switches a variant keeping the shared fields, and sends the tag in every item', () => {
    const f = form(makers, { makers: [{ process: 'market-maker', market: 'hl::BTC', max_order_notional: '100', sell: false }] })
    f.set(['makers', 0], 'process', 'spread-maker')
    expect(f.sent().makers).toEqual([{ process: 'spread-maker', market: 'hl::BTC', sell: false }])
    expect(f.field(['makers', 0], 'order_notional')).not.toBeNull()
    expect(f.field(['makers', 0], 'max_order_notional')).toBeNull()
    f.set(['makers', 0], 'order_notional', '50')
    expect(f.sent().makers).toEqual([{ process: 'spread-maker', market: 'hl::BTC', sell: false, order_notional: '50' }])
    // An item of a list is always one of its variants: clearing the cell changes nothing.
    f.set(['makers', 0], 'process', undefined)
    expect(f.sent().makers).toEqual([{ process: 'spread-maker', market: 'hl::BTC', sell: false, order_notional: '50' }])
  })

  it('starts a new item on the first variant, sent as it is', () => {
    const f = form(makers, { makers: [] })
    f.add(['makers'])
    expect(f.at(['makers', 0]).col.value).toEqual({ process: 'market-maker' })
    f.set(['makers', 0], 'process', 'dydx-market-maker')
    expect(f.sent().makers).toEqual([{ process: 'dydx-market-maker' }])
    // What the variant picked needs is asked for on its cells.
    expect(f.problems()[pathKey(['makers', 0, 'market'])]).toBe('required')
    f.set(['makers', 0], 'market', 'dydx::ETH-USD')
    expect(f.sent().makers).toEqual([{ process: 'dydx-market-maker', market: 'dydx::ETH-USD' }])
  })

  it('puts each issue on its cell, the variant\'s in the loc; one about an item as a whole over the table', () => {
    const issues: Issues = {
      'makers.0.market-maker.max_order_notional': 'Field required',
      'makers.1.spread-maker': 'Value error, needs a floor',
    }
    const f = form(makers, { makers: [{ process: 'market-maker', market: 'x' }, { process: 'spread-maker', market: 'y' }] }, { issues })
    expect(f.issue(['makers', 0], 'max_order_notional')).toBe('Field required')
    expect(f.issue(['makers', 0], 'market')).toBeUndefined()
    expect(f.sec(['makers']).issues).toEqual(['2: Value error, needs a floor'])
  })

  it('numbers the issues as the list is sent: every item counts, an empty one too', () => {
    const issues: Issues = { 'makers.1.spread-maker.order_notional': 'Field required' }
    const f = form(makers, { makers: [{ process: 'market-maker' }, { process: 'spread-maker', market: 'y' }] }, { issues })
    expect(f.issue(['makers', 1], 'order_notional')).toBe('Field required')
  })
})

describe('an object that is one of several, or none', () => {
  /** `leg: A | B | None = None`, discriminated by `kind`. */
  const leg = fieldsOf({
    $defs: {
      A: { title: 'A', type: 'object', properties: { kind: { const: 'a' }, size: { type: 'integer', default: 1 } }, required: ['kind'] },
      B: { title: 'B', type: 'object', properties: { kind: { const: 'b' }, size: { type: 'integer', default: 1 }, venue: { type: 'string' } }, required: ['kind', 'venue'] },
    },
    properties: {
      leg: { anyOf: [{ oneOf: [{ $ref: '#/$defs/A' }, { $ref: '#/$defs/B' }], discriminator: { propertyName: 'kind' } }, { type: 'null' }], default: null },
    },
  })

  it('picks a variant, keeps the shared fields on a switch, and is none again once its variant is cleared', () => {
    const issues: Issues = { 'leg.b.venue': 'Field required' }
    const f = form(leg, {}, { issues })
    // Until a variant is picked there is its row only, and it may stay empty.
    expect(f.sec(['leg']).rows).toEqual([{ key: 'kind', tag: true }])
    expect(f.field(['leg'], 'kind')).toMatchObject({ enum: ['a', 'b'], required: false })
    expect(f.problems()).toEqual({})
    f.set(['leg'], 'kind', 'a')
    f.set(['leg'], 'size', 3)
    expect(f.sent()).toEqual({ leg: { kind: 'a', size: 3 } })
    f.set(['leg'], 'kind', 'b')
    expect(f.sent()).toEqual({ leg: { kind: 'b', size: 3 } })
    expect(f.issue(['leg'], 'venue')).toBe('Field required')
    f.set(['leg'], 'kind', undefined)
    expect(f.sent()).toEqual({})
  })
})

describe('what stops a form from being sent', () => {
  const fields = fieldsOf({
    type: 'object', required: ['size', 'side'],
    $defs: { Hedger: { type: 'object', required: ['market'], properties: { market: { type: 'string' }, depth: { type: 'integer', default: 5 } } } },
    properties: {
      size: { type: 'number' }, side: { enum: ['buy', 'sell'] }, depth: { type: 'integer', default: 10 },
      hedger: { anyOf: [{ $ref: '#/$defs/Hedger' }, { type: 'null' }], default: null },
    },
  })

  it('is everything of the form\'s own that must be filled in, at once; not what has a default', () => {
    const f = form(fields, {})
    expect(f.problems()).toEqual({ size: 'required', side: 'required' })
    f.set([], 'size', 5)
    expect(f.problems()).toEqual({ side: 'required' })
    // A group that is sent is asked for what it must have too.
    f.set(['hedger'], 'depth', 7)
    expect(f.problems()).toEqual({ side: 'required', [pathKey(['hedger', 'market'])]: 'required' })
    expect(f.at(['hedger']).col).toMatchObject({ sent: true, loc: 'hedger' })
  })

  it('is text that is no value: it is kept, said to be wrong, and the value stays', () => {
    const f = form(fields, { size: 5, side: 'buy' })
    f.raw([], 'depth', 'abc')
    expect(f.problems()).toEqual({ depth: 'a number, like 1000 or 0.5' })
    expect(f.sent()).toEqual({ size: 5, side: 'buy' })
    // A value typed after it takes its place.
    f.set([], 'depth', 20)
    expect(f.problems()).toEqual({})
    expect(f.doc.raw).toEqual({})
  })
})

describe('an edit, compared with what is there', () => {
  const fields = fieldsOf({
    type: 'object',
    $defs: { Leg: { type: 'object', required: ['market'], properties: { market: { type: 'string' }, size: { type: 'string', default: '1' } } } },
    properties: {
      depth: { type: 'integer', default: 10 }, wide: { anyOf: [{ type: 'number' }, { type: 'string' }], default: 1 }, note: { type: 'string' },
      legs: { type: 'array', items: { $ref: '#/$defs/Leg' }, default: [] },
    },
  })
  const base = { depth: 10, wide: '2', legs: [{ market: 'a' }, { market: 'b', size: '3' }] }
  const edit = () => form(fields, base, { base })

  it('counts a cell once it differs in effect: a default typed out, or the old value typed back, is no change', () => {
    const f = edit()
    expect(f.changes()).toEqual([])
    f.set([], 'depth', 25)
    expect(f.changed([], 'depth')).toBe(true)
    expect(f.changes()).toEqual(['set depth'])
    f.set([], 'depth', 10)
    expect(f.changes()).toEqual([])
    // Blank stands for the default, which is what it had.
    f.set([], 'depth', undefined)
    expect(f.changes()).toEqual([])
    // Typed back, the value is stored as it was: text stays text.
    f.set([], 'wide', 5)
    f.set([], 'wide', 2)
    expect(f.doc.values.wide).toBe('2')
    expect(f.changes()).toEqual([])
  })

  it('puts a cell back to what it had', () => {
    const f = edit()
    f.set([], 'note', 'hello')
    f.set(['legs', 1], 'size', '9')
    expect(f.changes()).toEqual(['set note', 'set legs.1.size'])
    f.back(['legs', 1], 'size')
    f.back([], 'note')
    expect(f.changes()).toEqual([])
    expect(f.sent()).toEqual(base)
  })

  it('keeps a removed item in sight until it is applied, the others on their numbers, and puts it back', () => {
    const f = edit()
    f.remove(['legs', 0])
    expect(f.sec(['legs']).cols.map(c => [c.head, c.state])).toEqual([['1', 'removed'], ['2', 'same']])
    expect(f.changes()).toEqual(['removed legs.0'])
    expect(f.sent().legs).toEqual([{ market: 'b', size: '3' }])
    // What is left is sent first, so its issues are numbered from there.
    expect(f.at(['legs', 1]).col.own).toBe('legs.0')
    f.restore(['legs', 0])
    expect(f.changes()).toEqual([])
    expect(f.sent()).toEqual(base)
  })

  it('counts a new item as one change whatever it holds, and drops it at once when removed', () => {
    const f = edit()
    f.add(['legs'])
    f.set(['legs', 2], 'market', 'c')
    f.set(['legs', 2], 'size', '4')
    expect(f.sec(['legs']).cols.map(c => c.state)).toEqual(['same', 'same', 'new'])
    expect(f.changes()).toEqual(['new legs.2'])
    f.remove(['legs', 2])
    expect(f.sec(['legs']).cols).toHaveLength(2)
    expect(f.changes()).toEqual([])
  })

  it('counts what a variant switch drops, and brings it back with the variant', () => {
    const makers = only(groupSchema, 'makers')
    const was = { makers: [{ process: 'market-maker', market: 'hl::BTC', max_order_notional: '100' }] }
    const f = form(makers, was, { base: was })
    f.set(['makers', 0], 'process', 'spread-maker')
    const c = f.cell(['makers', 0], 'max_order_notional')
    expect(droppedValue(c.sec, c.col, c.row)).toBe('100')
    expect(f.changes()).toEqual(['set makers.0.process', 'dropped makers.0.max_order_notional'])
    f.back(['makers', 0], 'max_order_notional')
    expect(f.changes()).toEqual([])
    expect(f.sent()).toEqual(was)
  })
})

describe('a long table', () => {
  const props = Object.fromEntries(Array.from({ length: FOLD_AFTER + 2 }, (_, i) => [`k${i}`, { type: 'integer', default: i }]))
  const fields = fieldsOf({ type: 'object', required: ['must'], properties: { must: { type: 'string' }, ...props } })
  const set = (values: Record<string, unknown>, issues: Issues = {}, raw: Record<string, string> = {}) => {
    const doc = { ...newDoc(values), raw }
    const [sec] = sections(fields, doc, { issues })
    return sec.rows.filter(r => rowSet(sec, r, doc, issues)).map(r => r.key)
  }

  it('shows what must be filled in and what is set; a value at its default is not set', () => {
    expect(set({})).toEqual(['must'])
    expect(set({ k1: 5, k3: 3 })).toEqual(['must', 'k1'])
  })

  it('always shows a cell with an issue, or holding text that is no value', () => {
    expect(set({}, { k2: 'Input should be a valid integer' })).toEqual(['must', 'k2'])
    expect(set({}, {}, { k6: '-' })).toEqual(['must', 'k6'])
  })

  it('is searched by name, group, description and value, each word from its start', () => {
    expect(found('max not', 'max_long_notional')).toBe(true)
    expect(found('otional', 'max_long_notional')).toBe(false)
    const doc = newDoc({ k4: 77 })
    const [sec] = sections(fields, doc)
    expect(sec.rows.filter(r => rowFound(sec, r, '77')).map(r => r.key)).toEqual(['k4'])
    expect(sec.rows.filter(r => rowFound(sec, r, 'k1')).map(r => r.key)).toEqual(['k1', 'k10', 'k11', 'k12', 'k13'])
  })
})

describe('the engine\'s issues', () => {
  it('leave a cell once it is edited, with those below it', () => {
    const issues: Issues = { depth: 'too deep', 'legs.0.size': 'too big', 'legs.0.size.x': 'odd', 'legs.1.size': 'too small' }
    expect(withoutIssues(issues, 'legs.0.size')).toEqual({ depth: 'too deep', 'legs.1.size': 'too small' })
    expect(withoutIssues(issues, 'legs.0.market')).toBe(issues)
    expect(withoutIssues(issues, null)).toBe(issues)
  })
})

describe('undo', () => {
  it('goes back to the last state that differs, one step per change', () => {
    const undo = new Undo<{ n: number }>()
    const [a, b, c] = [{ n: 1 }, { n: 2 }, { n: 3 }]
    undo.step(a)
    undo.step(a)
    undo.step(b)
    expect(undo.back(c)).toBe(b)
    expect(undo.back(b)).toBe(a)
    expect(undo.back(a)).toBeUndefined()
  })

  it('skips a step that changed nothing', () => {
    const undo = new Undo<{ n: number }>()
    undo.step({ n: 1 })
    undo.step({ n: 2 })
    expect(undo.back({ n: 2 })).toEqual({ n: 1 })
  })
})

it('names a cell by where its value is', () => {
  const f = form(only(hedgerSchema, 'hedges'), { hedges: [{ market: { market: 'hl::BNB' } }] })
  const c = f.cell(['hedges', 0], 'slippage')
  expect(cellKey(c.col, c.row)).toBe(pathKey(['hedges', 0, 'slippage']))
})
