import { describe, expect, it } from 'vitest'
import type { Process, ProcessSchema, StackKind } from './types'
import {
  canonical, fmtIsoDuration, fieldIssue, fieldLabel, fieldUnit, formFields, initialValues, isSet,
  issuesByPath, labelText, listItems, noneText, optionLabel, paramIssues,
  codeSpans, displayName, restartSentence,
  nestedFields, objectItemFields, ownIssue, pathWords, pruneValues, strayIssues, switchVariant,
  variantOf, variantPath,
} from './utils'
import hedgerSchema from './fixtures/hedger-schema.json'
import formsSchema from './fixtures/forms-schema.json'
import stackKinds from './fixtures/stack-kinds.json'
import hedgeGroupSchema from './fixtures/market-group-schema.json'

/** A MarketGroup-like kind: nested models, decimals, a free dict, a pattern, market ids. */
const hedgeGroup = (stackKinds as unknown as StackKind[])[0]
const groupFields = formFields(hedgeGroup)

/** A process with just a params schema, as the form reads it. */
function proc(schema: unknown): Process {
  return { name: 'p', schema: schema as ProcessSchema } as Process
}

function field(schema: unknown, key: string) {
  const f = formFields(proc(schema)).find(f => f.key === key)
  if (!f) throw new Error(`no field ${key}`)
  return f
}

describe('lists of objects', () => {
  it('give the Hedger hedges a row per entry with a market-spec picker', () => {
    const hedges = field(hedgerSchema, 'hedges')
    expect(hedges.type).toBe('array')
    expect(hedges.item).toBeUndefined()
    expect(fieldLabel(hedges)).toBe('array[object]')
    expect(hedges.fields?.map(f => [f.key, f.type, f.required])).toEqual([
      ['market', 'market-spec', true],
      ['max_long_notional', 'number', false],
      ['max_short_notional', 'number', false],
      ['max_order_notional', 'number', false],
      ['slippage', 'number', false],
    ])
    expect(hedges.fields?.[1].default).toBeNull()
  })

  it('keep lists of market specs on the market list', () => {
    const listen = field(hedgerSchema, 'listen')
    expect(listen.item).toBe('market-spec')
    expect(listen.fields).toBeUndefined()
    expect(field(formsSchema, 'specs').item).toBe('market-spec')
    expect(field(formsSchema, 'by_name')).toMatchObject({ type: 'object', item: 'market-spec' })
    expect(field(formsSchema, 'by_name').fields).toBeUndefined()
  })

  it('nest, with each sub-field typed by the same logic', () => {
    const baskets = field(formsSchema, 'baskets')
    const [name, legs, markets] = baskets.fields ?? []
    expect(name).toMatchObject({ key: 'name', type: 'string', required: true })
    expect(markets).toMatchObject({ key: 'markets', type: 'array', item: 'market' })
    expect(legs.fields?.map(f => [f.key, f.type])).toEqual([
      ['spec', 'market-spec'], ['side', 'enum'], ['post_only', 'boolean'], ['tags', 'array'],
    ])
    expect(legs.fields?.[1].enum).toEqual(['buy', 'sell'])
    expect(legs.fields?.[2].default).toBe(true)
    expect(legs.fields?.[3].fields).toBeUndefined()
  })

  it('cover nullable lists, but not lists of plain values', () => {
    expect(field(formsSchema, 'maybe_legs').fields?.map(f => f.key)).toEqual(['spec', 'side', 'post_only', 'tags'])
    expect(field(formsSchema, 'numbers').fields).toBeUndefined()
    expect(field(formsSchema, 'size').fields).toBeUndefined()
  })

  it('stop nesting a self-referencing schema', () => {
    let depth = 0
    let f = field(formsSchema, 'tree')
    while (f.fields) {
      depth++
      f = f.fields.find(x => x.key === 'children')!
    }
    expect(depth).toBe(4)
    expect(f.type).toBe('array')
  })

  it('default to empty', () => {
    expect(initialValues(proc(hedgerSchema)).hedges).toBe('')
    const schema = formsSchema as unknown as ProcessSchema
    expect(objectItemFields(schema.properties!.baskets, schema.$defs)).not.toBeNull()
  })
})

describe('list items', () => {
  it('leave out only empty rows', () => {
    expect(listItems([{}, { a: null }, '', null, 'hl::BNB', { market: 'x' }])).toEqual([
      { a: null }, 'hl::BNB', { market: 'x' },
    ])
  })
})

function groupField(key: string) {
  const f = groupFields.find(f => f.key === key)
  if (!f) throw new Error(`no field ${key}`)
  return f
}

describe('stack kind forms', () => {
  it('nest a model that is not in a list, with its fields typed by the same logic', () => {
    const hedger = groupField('hedger')
    expect(hedger).toMatchObject({ type: 'object', required: true })
    expect(fieldLabel(hedger)).toBe('object')
    expect(hedger.fields?.map(f => [f.key, f.type, f.required])).toEqual([
      ['market', 'market-spec', true], ['max_notional', 'number', false], ['slippage', 'number', false],
    ])
    const quote = groupField('makers').fields?.find(f => f.key === 'quote')
    expect(quote).toMatchObject({ type: 'object', default: { spread_bps: 10, size: '100' } })
    expect(quote?.fields?.map(f => f.key)).toEqual(['spread_bps', 'size'])
  })

  it('edit a free dict as JSON, a MarketSpec with its picker', () => {
    expect(groupField('extra')).toMatchObject({ type: 'object', json: true, default: {} })
    expect(groupField('extra').fields).toBeUndefined()
    expect(groupField('makers').fields?.find(f => f.key === 'overrides')?.json).toBe(true)
    expect(groupField('hedger').fields?.[0].json).toBeUndefined()
    expect(field(formsSchema, 'numbers').json).toBe(true)
  })

  it('take decimals as strings, nullable ones too', () => {
    const [, notional] = groupField('hedger').fields ?? []
    expect(notional).toMatchObject({ type: 'number', decimal: true, default: '5000' })
    expect(fieldLabel(notional)).toBe('decimal')
    expect(groupField('floor')).toMatchObject({ type: 'number', decimal: true, default: null })
    expect(groupField('makers').fields?.find(f => f.key === 'quote')?.fields?.[0].decimal).toBeUndefined()
  })

  it('take a float | str with a number default as a number, not a decimal', () => {
    // `model_json_schema()` (pydantic 2.14) of `a: Decimal = Decimal('1')`, `c: float | str = 5`:
    // the same anyOf, told apart only by the default.
    const schema = {
      properties: {
        a: { anyOf: [{ type: 'number' }, { type: 'string' }], default: '1', title: 'A' },
        c: { anyOf: [{ type: 'number' }, { type: 'string' }], default: 5, title: 'C' },
      },
    }
    expect(field(schema, 'a').decimal).toBe(true)
    expect(field(schema, 'c')).toMatchObject({ type: 'number' })
    expect(field(schema, 'c').decimal).toBeUndefined()
  })

  it('hint a pattern, and pick asset and market ids', () => {
    const schema = { properties: { slug: { type: 'string', pattern: '^[a-z0-9-]+$', title: 'Slug' } } }
    expect(field(schema, 'slug')).toMatchObject({ type: 'string', hint: '^[a-z0-9-]+$' })
    expect(groupField('asset')).toMatchObject({ type: 'asset', required: true })
    expect(groupField('asset').hint).toBeUndefined()
    expect(groupField('makers').fields?.find(f => f.key === 'market')).toMatchObject({ type: 'market' })
    expect(groupField('makers').fields?.find(f => f.key === 'market')?.hint).toBeUndefined()
  })

  it('send only what differs from the defaults, nested and in list items', () => {
    const values = {
      asset: 'btc',
      hedger: { market: 'hl::BTC', max_notional: '5000', slippage: '0.003' },
      makers: [{ market: 'hl::BTC', process: 'market-maker', quote: { spread_bps: 10, size: '200' } }, { market: 'x:y:z' }],
      floor: null,
      extra: {},
      killed: false,
      unknown: 1,
    }
    expect(pruneValues(values, groupFields)).toEqual({
      asset: 'btc',
      hedger: { market: 'hl::BTC', slippage: '0.003' },
      makers: [{ market: 'hl::BTC', quote: { size: '200' } }, { market: 'x:y:z' }],
      unknown: 1,
    })
    expect(pruneValues({ makers: [{ quote: { spread_bps: 10 } }] }, groupFields)).toEqual({ makers: [{}] })
    // A required object stays, even empty, so the engine says what it misses.
    expect(pruneValues({ hedger: {}, killed: true, extra: { a: 1 } }, groupFields)).toEqual({ hedger: {}, killed: true, extra: { a: 1 } })
    expect(canonical({ b: 1, a: { d: 2, c: 3 } })).toBe(canonical({ a: { c: 3, d: 2 }, b: 1 }))
  })

  /** `quote: Quote = Quote(spread_bps=20)` and `sub: Quote | None = None`, Quote's spread_bps defaulting to 10. */
  const quoteSchema = {
    $defs: {
      Quote: {
        type: 'object',
        properties: { spread_bps: { type: 'integer', default: 10 }, size: { type: 'integer', default: 100 } },
      },
    },
    properties: {
      quote: { $ref: '#/$defs/Quote', default: { spread_bps: 20, size: 100 } },
      sub: { anyOf: [{ $ref: '#/$defs/Quote' }, { type: 'null' }], default: null },
    },
  }
  const quoteFields = formFields(proc(quoteSchema))

  it('take a nested object\'s blank inputs from the field\'s default, not the model\'s', () => {
    const quote = quoteFields.find(f => f.key === 'quote')!
    expect(nestedFields(quote).map(f => f.default)).toEqual([20, 100])
    // At the field's default: left out, the engine applies it.
    expect(pruneValues({ quote: { spread_bps: 20 } }, quoteFields)).toEqual({})
    // The model's default typed in: sent, since leaving it out would apply 20.
    expect(pruneValues({ quote: { spread_bps: 10 } }, quoteFields)).toEqual({ quote: {} })
    // Another input set: the blank spread stays at 20.
    expect(pruneValues({ quote: { size: 5 } }, quoteFields)).toEqual({ quote: { spread_bps: 20, size: 5 } })
  })

  it('send an optional object set to its model\'s defaults, rather than None', () => {
    expect(pruneValues({ sub: { spread_bps: 10 } }, quoteFields)).toEqual({ sub: {} })
    expect(pruneValues({ sub: null }, quoteFields)).toEqual({})
  })
})

describe('issues the engine found in the request as a whole', () => {
  it('are keyed as those it finds in the params, so they land on the same cells', () => {
    const whole = issuesByPath([{ loc: ['body', 'params', 'order_notional'], msg: 'Input should be a valid decimal' }, { loc: ['body', 'params'], msg: 'bad' }])
    expect(paramIssues(whole)).toEqual({ order_notional: 'Input should be a valid decimal', '': 'bad' })
    expect(paramIssues({ depth: 'too big' })).toEqual({ depth: 'too big' })
  })
})

describe('issues on loc paths', () => {
  const issues = issuesByPath([
    { loc: ['hedger', 'market'], msg: 'Field required' },
    { loc: ['hedger', 'slippage'], msg: 'Input should be a valid decimal' },
    { loc: ['makers', 1, 'quote', 'size'], msg: 'too big' },
    { loc: ['makers', 1, 'quote', 'size'], msg: 'not round' },
    { loc: ['makers', 0, 'colour'], msg: 'Extra inputs are not permitted' },
    { loc: ['extra', 'a', 'b'], msg: 'bad' },
    { loc: ['nope'], msg: 'Extra inputs are not permitted' },
  ])

  it('key issues by their full path', () => {
    expect(issues['makers.1.quote.size']).toBe('too big; not round')
    expect(pathWords('makers.1.quote.size')).toBe('makers → item 2 → quote → size')
  })

  it('put each issue on the input at its path; a leaf takes the ones below it', () => {
    const hedger = groupField('hedger')
    expect(fieldIssue(issues, 'hedger', hedger)).toBeUndefined()
    expect(fieldIssue(issues, 'hedger.market', hedger.fields![0])).toBe('Field required')
    expect(fieldIssue(issues, 'extra', groupField('extra'))).toBe('a → b: bad')
    expect(fieldIssue(issues, 'makers.1.quote.size', groupField('makers').fields![2].fields![1])).toBe('too big; not round')
  })

  it('list the issues no input shows', () => {
    const values = { hedger: {}, makers: [{ market: 'a' }, { market: 'b' }], extra: { a: 1 } }
    expect(strayIssues(issues, groupFields, values)).toEqual({
      'makers.0.colour': 'Extra inputs are not permitted',
      nope: 'Extra inputs are not permitted',
    })
    // An item that isn't an object has no inputs: the ones below it are stray, its own is shown.
    const raw = issuesByPath([{ loc: ['makers', 0, 'market'], msg: 'bad' }, { loc: ['makers', 0], msg: 'not an object' }])
    expect(strayIssues(raw, groupFields, { makers: ['hl::BTC'] })).toEqual({ 'makers.0.market': 'bad' })
    // An item the form doesn't have (yet) has nowhere to show its issues.
    expect(Object.keys(strayIssues(issues, groupFields, { makers: [] }))).toContain('makers.1.quote.size')
  })
})

describe('tagged unions', () => {
  /** A `MarketGroup.kind_schema()`: `makers: list[MarketMaker | DydxMarketMaker | SpreadMaker]`, tagged by `process`. */
  const hgFields = formFields(proc(hedgeGroupSchema))
  const makers = hgFields.find(f => f.key === 'makers')!
  const union = makers.union!

  /** `a: A | B` (discriminated, nullable) and `c: list[A | B]` (not discriminated), `kind` the tag. */
  const abSchema = {
    $defs: {
      A: { title: 'A', type: 'object', properties: { kind: { const: 'a', type: 'string' }, x: { type: 'integer', default: 1 } }, required: ['kind'] },
      B: { title: 'B', type: 'object', properties: { kind: { enum: ['b'], type: 'string' }, x: { type: 'integer', default: 2 }, y: { type: 'string' } }, required: ['kind', 'y'] },
    },
    properties: {
      a: {
        anyOf: [{ oneOf: [{ $ref: '#/$defs/A' }, { $ref: '#/$defs/B' }], discriminator: { propertyName: 'kind' } }, { type: 'null' }],
        default: null,
      },
      c: { type: 'array', items: { anyOf: [{ $ref: '#/$defs/A' }, { $ref: '#/$defs/B' }] }, default: [] },
      d: { type: 'array', items: { anyOf: [{ type: 'object', properties: { p: { type: 'string' } } }, { type: 'string' }] } },
    },
  }
  const ab = formFields(proc(abSchema))

  it('give a list of makers a variant per process, with each one\'s fields typed as elsewhere', () => {
    expect(makers).toMatchObject({ type: 'array', fields: undefined, json: undefined })
    expect(fieldLabel(makers)).toBe('array[object]')
    expect(union.tag).toBe('process')
    expect(union.variants.map(v => [v.value, v.title, v.loc])).toEqual([
      ['market-maker', 'MarketMaker', 'market-maker'],
      ['dydx-market-maker', 'DydxMarketMaker', 'dydx-market-maker'],
      ['spread-maker', 'SpreadMaker', 'spread-maker'],
    ])
    const dydx = union.variants[1].fields
    expect(dydx.map(f => f.key)).not.toContain('process')
    expect(dydx.find(f => f.key === 'max_long_inflight_notional')).toMatchObject({ type: 'number', decimal: true, required: true })
    expect(dydx.find(f => f.key === 'multiplier')).toMatchObject({ decimal: true, default: '1', required: false })
    expect(dydx.find(f => f.key === 'buy')).toMatchObject({ type: 'boolean', default: true })
    expect(dydx.find(f => f.key === 'params')).toMatchObject({ type: 'object', json: true })
    // The takers are plain models: a list of objects as before.
    expect(hgFields.find(f => f.key === 'takers')?.fields?.map(f => f.key)).toContain('long_edge_bps')
  })

  it('read a nullable discriminated union and an anyOf of models tagged by a constant', () => {
    const [a, c, d] = ab
    expect(a).toMatchObject({ type: 'object', json: undefined, default: null })
    expect(a.union?.variants.map(v => [v.value, v.loc, v.fields.map(f => f.key)])).toEqual([
      ['a', 'a', ['x']], ['b', 'b', ['x', 'y']],
    ])
    expect(a.union?.variants[1].fields[1].required).toBe(true)
    // Not discriminated: pydantic names the variant in a `loc` by its model.
    expect(c.union?.variants.map(v => [v.value, v.loc])).toEqual([['a', 'A'], ['b', 'B']])
    expect(c.type).toBe('array')
    // An object or a string: no tag to tell them apart, so JSON.
    expect(d).toMatchObject({ json: true, union: undefined })
  })

  it('switch an item to another variant, keeping what they share', () => {
    const item = { process: 'market-maker', market: 'hl::BTC', buy: false, max_order_notional: '100', note: 1 }
    expect(switchVariant(union, item, 'spread-maker')).toEqual({ process: 'spread-maker', market: 'hl::BTC', buy: false, note: 1 })
    expect(Object.keys(switchVariant(union, item, 'spread-maker'))[0]).toBe('process')
    expect(switchVariant(union, {}, 'market-maker')).toEqual({ process: 'market-maker' })
    expect(variantOf(union, { process: 'spread-maker' })?.title).toBe('SpreadMaker')
    expect(variantOf(union, { process: 'nope' })).toBeUndefined()
  })

  it('switch a shared nested model to the new variant\'s, dropping keys it lacks', () => {
    // Typed `params` per process (a typed market group): `keep_pnl` is a market-maker's only.
    const schema = {
      $defs: {
        MP: { type: 'object', properties: { keep_pnl: { type: 'string' }, dry_run: { type: 'boolean', default: false } } },
        DP: { type: 'object', properties: { ttl: { type: 'integer' }, dry_run: { type: 'boolean', default: false } } },
        M: { title: 'M', type: 'object', properties: { process: { const: 'market-maker' }, params: { $ref: '#/$defs/MP', default: {} } }, required: ['process'] },
        D: { title: 'D', type: 'object', properties: { process: { const: 'dydx-market-maker' }, params: { $ref: '#/$defs/DP', default: {} } }, required: ['process'] },
      },
      type: 'object',
      properties: {
        makers: { type: 'array', items: { oneOf: [{ $ref: '#/$defs/M' }, { $ref: '#/$defs/D' }], discriminator: { propertyName: 'process' } } },
      },
    }
    const [typed] = formFields(proc(schema))
    const item = { process: 'market-maker', params: { keep_pnl: '1', dry_run: true, other: 2 } }
    expect(switchVariant(typed.union!, item, 'dydx-market-maker')).toEqual({ process: 'dydx-market-maker', params: { dry_run: true, other: 2 } })
  })

  it('leave out items with nothing but their tag', () => {
    expect(listItems([{ process: 'market-maker' }, { process: 'spread-maker', market: 'x' }, {}], 'process')).toEqual([
      { process: 'spread-maker', market: 'x' },
    ])
  })

  it('send the tag always and each variant\'s fields pruned by its own defaults', () => {
    const values = {
      asset: 'btc',
      makers: [
        { process: 'market-maker', market: 'hl::BTC', multiplier: '1', buy: true, sell: false, long_edge_bps: '2', short_edge_bps: '2', max_order_notional: '100', params: {} },
        { process: 'spread-maker', market: 'dydx::BTC-USD', leverage: '', order_notional: '50', signal: null },
        { process: 'other', market: 'x', multiplier: '1' },
        'hl::ETH',
      ],
    }
    expect(pruneValues(values, hgFields)).toEqual({
      asset: 'btc',
      makers: [
        { process: 'market-maker', market: 'hl::BTC', sell: false, long_edge_bps: '2', short_edge_bps: '2', max_order_notional: '100' },
        { process: 'spread-maker', market: 'dydx::BTC-USD', order_notional: '50' },
        { process: 'other', market: 'x', multiplier: '1' },
        'hl::ETH',
      ],
    })
    expect(pruneValues({ a: { kind: 'b', x: 2, y: 'z' } }, ab)).toEqual({ a: { kind: 'b', y: 'z' } })
    expect(pruneValues({ a: { kind: 'a', x: 1 } }, ab)).toEqual({ a: { kind: 'a' } })
    expect(pruneValues({ a: null, c: [] }, ab)).toEqual({})
  })

  it('put issues with the variant in their loc on the variant\'s inputs', () => {
    const issues = issuesByPath([
      { loc: ['makers', 0, 'market-maker', 'market'], msg: 'Field required' },
      { loc: ['makers', 0, 'market-maker', 'params', 'ttl'], msg: 'bad' },
      { loc: ['makers', 1], msg: "Input tag 'x' found using 'process' does not match any of the expected tags" },
      { loc: ['makers', 2, 'spread-maker'], msg: 'Value error, sell needs a floor' },
      { loc: ['makers', 2, 'spread-maker', 'colour'], msg: 'Extra inputs are not permitted' },
      { loc: ['a', 'b', 'y'], msg: 'Field required' },
      { loc: ['a', 'b'], msg: 'odd' },
      { loc: ['c', 0, 'A', 'kind'], msg: "Input should be 'a'" },
      { loc: ['c', 0, 'B', 'y'], msg: 'Field required' },
    ])
    const v = union.variants[0]
    expect(fieldIssue(issues, 'makers.0.market-maker.market', v.fields[0])).toBe('Field required')
    expect(fieldIssue(issues, 'makers.0.market-maker.params', v.fields.find(f => f.key === 'params')!)).toBe('ttl: bad')
    expect(fieldIssue(issues, 'makers', makers)).toBeUndefined()
    // Without the prefix pydantic puts before a validator's own words.
    expect(ownIssue(issues, 'makers.2', union, { process: 'spread-maker' })).toBe('sell needs a floor')
    expect(ownIssue(issues, 'makers.1', union, { process: 'x' })).toMatch(/does not match/)
    expect(variantPath(union, 'makers.0', { process: 'market-maker' })).toBe('makers.0.market-maker')
    expect(variantPath(union, 'makers.0', { process: 'x' })).toBeNull()
    // A single union shows the issue about its variant itself.
    expect(fieldIssue(issues, 'a', ab[0])).toBe('odd')

    const values = {
      makers: [{ process: 'market-maker', market: '' }, { process: 'x' }, { process: 'spread-maker' }],
      a: { kind: 'b' },
      c: [{ kind: 'b' }],
    }
    expect(strayIssues(issues, [...hgFields, ...ab], values)).toEqual({
      'makers.2.spread-maker.colour': 'Extra inputs are not permitted',
    })
    // An item of no known variant has no inputs: the issues below it are stray.
    expect(Object.keys(strayIssues(issues, hgFields, { makers: [{ process: 'zzz' }] }))).toContain('makers.0.market-maker.market')
  })
})

describe('labels', () => {
  const f = { key: 'k', title: 'K', enum: [] as unknown[], required: false, default: undefined as unknown }
  const num = (key: string, title: string) => ({ ...f, key, title, type: 'number' as const })

  it('say a field\'s name in plain words, its unit apart', () => {
    expect(labelText(num('long_edge_bps', 'Long Edge Bps'))).toBe('Long edge')
    expect(fieldUnit(num('long_edge_bps', 'Long Edge Bps'))).toEqual({ unit: 'bps', title: 'basis points' })
    // A notional keeps its word: USD alone wouldn't say what of.
    expect(labelText(num('max_order_notional', 'Max Order Notional'))).toBe('Max order notional')
    expect(fieldUnit(num('max_order_notional', 'Max Order Notional'))?.unit).toBe('USD')
    expect(labelText(num('throttle_seconds', 'Throttle Seconds'))).toBe('Throttle')
    expect(fieldUnit(num('throttle_seconds', 'Throttle Seconds'))?.unit).toBe('s')
    expect(labelText(num('keep_pnl', 'Keep Pnl'))).toBe('Keep PnL')
    expect(labelText(num('quote_cache_ttl', 'Quote Cache Ttl'))).toBe('Quote cache TTL')
    expect(labelText(num('bps', 'Bps'))).toBe('Bps')
    expect(fieldUnit(num('slippage', 'Slippage'))).toBeUndefined()
    // Only a number has a unit, and a title the schema's author wrote is kept.
    expect(fieldUnit({ ...f, key: 'note_bps', type: 'string' })).toBeUndefined()
    expect(labelText({ ...f, key: 'note_bps', title: 'Note Bps', type: 'string' })).toBe('Note bps')
    expect(labelText(num('size', 'Order size (USD)'))).toBe('Order size (USD)')
    expect(labelText({ ...f, key: 'market', title: 'market', type: 'market-spec' })).toBe('Market')
  })

  it('say what a blank input stands for', () => {
    expect(noneText({ default: null, required: false, description: 'Largest long (None: unlimited)' })).toBe('unlimited')
    expect(noneText({ default: null, required: false, description: 'Largest long' })).toBeUndefined()
    expect(noneText({ default: '1', required: false, description: 'x (None: unlimited)' })).toBeUndefined()
    // In the words of who fills the form in, not the schema's.
    expect(noneText({ default: null, required: false, description: "Collateral id (None: the SDK's)" })).toBe('account default')
    expect(noneText({ default: null, required: false, description: "Slippage here (None: the hedger's)" })).toBe('same as hedger')
  })

  it('name an enum value', () => {
    expect(optionLabel('cancel_place')).toBe('cancel place')
    expect(optionLabel(3)).toBe('3')
  })
})

describe('names and notes in the reader\'s words', () => {
  const f = { key: 'k', title: 'K', enum: [] as unknown[], required: false, type: 'number' as const }

  it('names a process or a kind, never by its raw id', () => {
    expect(displayName('market-maker')).toBe('Market maker')
    expect(displayName('dydx-market-maker')).toBe('dYdX market maker')
    expect(displayName('spread-maker')).toBe('Spread maker')
    expect(displayName('market-group')).toBe('Market group')
    expect(displayName('risk_watch')).toBe('Risk watch')
    expect(displayName('pnl-feed')).toBe('PnL feed')
    expect(displayName('as')).toBe('As')
    expect(displayName('')).toBe('')
  })

  it('tells the code in a description apart', () => {
    expect(codeSpans('Least edge, in bps (`long_pnl` = bps / 1e4)')).toEqual([
      { text: 'Least edge, in bps (', code: false }, { text: 'long_pnl', code: true }, { text: ' = bps / 1e4)', code: false },
    ])
    expect(codeSpans('plain')).toEqual([{ text: 'plain', code: false }])
  })

  it('words the restart policy', () => {
    const r = { on: 'error' as const, delay: 1, max_attempts: 5, limit: null, backoff: 2, max_delay: 30, reset_after: 60 }
    expect(restartSentence(r)).toBe('Restarts on error after 1s, doubling up to 30s; 5 attempts at most.')
    expect(restartSentence({ ...r, on: 'never' })).toBe('Never restarts.')
    expect(restartSentence({ ...r, on: 'always', delay: 0, max_attempts: null, limit: { max_restarts: 3, within: 600 } })).toBe('Always restarts; at most 3 per 10m.')
    expect(restartSentence({ ...r, backoff: 1.5, max_delay: null, max_attempts: null })).toBe('Restarts on error after 1s, ×1.5 each time.')
  })
})

describe('what a form shows first', () => {
  const f = { key: 'k', title: 'K', enum: [] as unknown[], required: false, type: 'number' as const }

  it('tells a value that is set from a blank or a default', () => {
    expect(isSet({ default: '0.001' }, '0.002')).toBe(true)
    expect(isSet({ default: '0.001' }, '0.001')).toBe(false)
    expect(isSet({ default: 5 }, '5')).toBe(false)
    expect(isSet({ default: null }, '0')).toBe(true)
    expect(isSet({ default: undefined }, 0)).toBe(true)
    expect(isSet({ default: true }, false)).toBe(true)
    expect(isSet({ default: null }, '')).toBe(false)
    expect(isSet({ default: null }, null)).toBe(false)
    expect(isSet({ default: undefined }, {})).toBe(false)
    expect(isSet({ default: undefined }, [])).toBe(false)
    expect(isSet({ default: { a: 1 } }, { a: 1 })).toBe(false)
    expect(isSet({ default: [] }, [{ market: 'x' }])).toBe(true)
  })
})

describe('task params', () => {
  it('shows durations the way people read them', () => {
    expect(fmtIsoDuration('PT5S')).toBe('5s')
    expect(fmtIsoDuration('PT1M30S')).toBe('1m 30s')
    expect(fmtIsoDuration('P1DT2H')).toBe('1d 2h')
    expect(fmtIsoDuration('PT0.5S')).toBe('0.5s')
    expect(fmtIsoDuration('sim:perp:BTC')).toBe('sim:perp:BTC')
    expect(fmtIsoDuration('P')).toBe('P')
  })
})
