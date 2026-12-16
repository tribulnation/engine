// @vitest-environment jsdom
import { afterEach, describe, expect, it } from 'vitest'
import { tick } from 'svelte'
import ObjectList from './ObjectList.svelte'
import FieldInput from './FieldInput.svelte'
import FieldRow from './FieldRow.svelte'
import KindParams from './KindParams.svelte'
import IncompleteProbe from '$lib/fixtures/IncompleteProbe.svelte'
import type { FormField, Process, ProcessSchema, StackKind } from '$lib/types'
import { formFields, PRUNED_FORM } from '$lib/utils'
import hedgerSchema from '$lib/fixtures/hedger-schema.json'
import formsSchema from '$lib/fixtures/forms-schema.json'
import stackKinds from '$lib/fixtures/stack-kinds.json'
import hedgeGroupSchema from '$lib/fixtures/market-group-schema.json'

function fieldOf(schema: unknown, key: string): FormField {
  const f = formFields({ schema: schema as ProcessSchema } as Process).find(f => f.key === key)
  if (!f) throw new Error(`no field ${key}`)
  return f
}

const hedges = fieldOf(hedgerSchema, 'hedges')

let target: HTMLElement

afterEach(() => {
  target?.remove()
})

/** Mount an `ObjectList` for `field` with `value`; `changes` collects what it sends. */
function mount(field: FormField, value: unknown) {
  target = document.createElement('div')
  document.body.appendChild(target)
  const changes: unknown[] = []
  const list = new ObjectList({ target, props: { id: 'hedges', fields: field.fields!, value } })
  list.$on('change', e => changes.push(e.detail))
  return { list, changes }
}

function input(el: Element, value: string) {
  const i = el as HTMLInputElement
  i.value = value
  i.dispatchEvent(new Event('input', { bubbles: true }))
}

function rows() {
  return [...target.querySelectorAll('.ol-row')]
}

describe('ObjectList', () => {
  it('renders a row per item with a market-spec picker and number inputs', async () => {
    mount(hedges, [
      { market: { market: 'hl::BNB', multiplier: '1' }, max_long_notional: '5000' },
      { market: { market: 'aster:perp:BNBUSDT', multiplier: '1' } },
    ])
    await tick()
    expect(rows()).toHaveLength(2)
    const first = rows()[0]
    const market = first.querySelector<HTMLInputElement>('#hedges-0-market')!
    expect(market.value).toBe('hl::BNB')
    expect(first.querySelector<HTMLInputElement>('[aria-label="Multiplier"]')!.value).toBe('1')
    expect(first.querySelector<HTMLInputElement>('#hedges-0-max_long_notional')!.value).toBe('5000')
    // A blank input says what leaving it blank means, and a number's unit is at its end.
    expect(first.querySelector<HTMLInputElement>('#hedges-0-max_long_notional')!.placeholder).toBe('unlimited')
    expect(first.querySelector('#hedges-0-max_long_notional')!.parentElement!.querySelector('.fi-unit')!.textContent).toBe('USD')
    // Labels are names: no type chip, no "default None"; a mark for what is required.
    expect([...first.querySelectorAll('label.fl')].map(l => l.textContent!.replace(/\s+/g, ' ').trim())).toEqual([
      'Market*',
      'Max long notional',
      'Max short notional',
      'Max order notional',
      'Slippage',
    ])
    expect(first.querySelector('label.fl')!.getAttribute('title')).toContain('market spec · required')
    expect(first.querySelector('.fl-req')!.getAttribute('title')).toBe('Required')
    expect(first.querySelector('.chip')).toBeNull()
  })

  it('edits a field and keeps the others, unknown keys included', async () => {
    const { changes } = mount(hedges, [
      { market: { market: 'hl::BNB', multiplier: '1' }, slippage: '0.002', note: 'keep', max_short_notional: null },
    ])
    await tick()
    expect(target.textContent).toContain('Kept as is: note=keep')
    input(target.querySelector('#hedges-0-max_long_notional')!, '5000')
    expect(changes.at(-1)).toEqual([
      { market: { market: 'hl::BNB', multiplier: '1' }, slippage: '0.002', note: 'keep', max_short_notional: null, max_long_notional: '5000' },
    ])
    input(target.querySelector('#hedges-0-slippage')!, '')
    expect(changes.at(-1)).toEqual([
      { market: { market: 'hl::BNB', multiplier: '1' }, note: 'keep', max_short_notional: null, max_long_notional: '5000' },
    ])
    input(target.querySelector('[aria-label="Multiplier"]')!, '10')
    expect(changes.at(-1)).toEqual([
      { market: { market: 'hl::BNB', multiplier: '10' }, note: 'keep', max_short_notional: null, max_long_notional: '5000' },
    ])
  })

  it('adds rows, leaving empty ones out, and removes them', async () => {
    const { changes } = mount(hedges, [{ market: { market: 'hl::BNB', multiplier: '1' } }])
    await tick()
    target.querySelector<HTMLButtonElement>('.ol > div:last-child button')!.click()
    await tick()
    expect(rows()).toHaveLength(2)
    expect(changes).toEqual([])
    const second = rows()[1]
    input(second.querySelector('input[id$="-market"]')!, 'aster:perp:BNBUSDT')
    expect(changes.at(-1)).toEqual([
      { market: { market: 'hl::BNB', multiplier: '1' } },
      { market: { market: 'aster:perp:BNBUSDT' } },
    ])
    rows()[0].querySelector<HTMLButtonElement>('[aria-label="Remove item 1"]')!.click()
    await tick()
    expect(rows()).toHaveLength(1)
    expect(changes.at(-1)).toEqual([{ market: { market: 'aster:perp:BNBUSDT' } }])
  })

  it('keeps an item that is not an object, shown as JSON', async () => {
    const { changes } = mount(hedges, ['hl::BNB', { market: { market: 'aster:perp:BNBUSDT', multiplier: '1' } }])
    await tick()
    expect(rows()[0].querySelector('.ol-raw')!.textContent).toBe('hl::BNB')
    input(rows()[1].querySelector('#hedges-1-slippage')!, '0.003')
    expect(changes.at(-1)).toEqual([
      'hl::BNB', { market: { market: 'aster:perp:BNBUSDT', multiplier: '1' }, slippage: '0.003' },
    ])
  })

  it('reports a number input that is not a number yet', async () => {
    target = document.createElement('div')
    document.body.appendChild(target)
    new IncompleteProbe({ target, props: { fields: hedges.fields!, value: [{ market: 'hl::BNB' }] } })
    await tick()
    const probe = target.querySelector('[data-incomplete]')!
    const el = target.querySelector<HTMLInputElement>('#hedges-0-slippage')!
    input(el, '-')
    await tick()
    expect(probe.getAttribute('data-incomplete')).toBe('true')
    expect(el.value).toBe('-')
    input(el, '-0.5')
    await tick()
    expect(probe.getAttribute('data-incomplete')).toBe('false')
  })

  it('nests lists of objects with their own fields', async () => {
    const baskets = fieldOf(formsSchema, 'baskets')
    const { changes } = mount(baskets, [
      { name: 'a', legs: [{ spec: { market: 'hl::BTC', multiplier: '1' }, side: 'buy' }] },
    ])
    await tick()
    const inner = rows()[0].querySelector('.ol')!
    expect(inner.querySelectorAll('.ol-row')).toHaveLength(1)
    expect(inner.querySelector<HTMLInputElement>('input[id$="-spec"]')!.value).toBe('hl::BTC')
    const toggle = inner.querySelector<HTMLInputElement>('input[type="checkbox"]')!
    expect(toggle.checked).toBe(true)
    toggle.click()
    expect(changes.at(-1)).toEqual([
      { name: 'a', legs: [{ spec: { market: 'hl::BTC', multiplier: '1' }, side: 'buy', post_only: false }] },
    ])
  })
})

describe('FieldInput', () => {
  it('renders a list of objects as an object list', async () => {
    target = document.createElement('div')
    document.body.appendChild(target)
    new FieldInput({ target, props: { field: hedges, id: 'field-hedges', value: [] } })
    await tick()
    expect(target.querySelector('.ol')).not.toBeNull()
  })

  it('keeps lists of market specs on the market list', async () => {
    target = document.createElement('div')
    document.body.appendChild(target)
    const listen = fieldOf(hedgerSchema, 'listen')
    new FieldInput({ target, props: { field: listen, id: 'field-listen', value: ['hl::BNB'] } })
    await tick()
    expect(target.querySelector('.ml')).not.toBeNull()
    expect(target.querySelector('.ol')).toBeNull()
  })
})

describe('issues on an empty row', () => {
  it('shows none, not even ones at a top-level path its nested inputs share', async () => {
    const makers = formFields(stackKinds[0] as unknown as Process).find(f => f.key === 'makers')!
    target = document.createElement('div')
    document.body.appendChild(target)
    new ObjectList({ target, props: { id: 'makers', fields: makers.fields!, value: [], path: 'makers', issues: { size: 'top-level', market: 'top-level' } } })
    await tick()
    target.querySelector<HTMLButtonElement>('.ol > div:last-child button')!.click()
    await tick()
    expect(rows()).toHaveLength(1)
    expect(target.querySelector('[id$="-quote-size"]')).not.toBeNull()
    expect(target.querySelector('.ferr')).toBeNull()
  })
})

describe('FieldInput, a nested object', () => {
  /** `quote: Quote = Quote(spread_bps=20)`, Quote's spread_bps defaulting to 10. */
  const quote = fieldOf({
    $defs: { Quote: { type: 'object', properties: { spread_bps: { type: 'integer', default: 10 } } } },
    properties: { quote: { $ref: '#/$defs/Quote', default: { spread_bps: 20 } } },
  }, 'quote')

  function placeholder(context?: Map<unknown, unknown>): string {
    target = document.createElement('div')
    document.body.appendChild(target)
    new FieldInput({ target, props: { field: quote, id: 'q', value: {} }, context })
    return target.querySelector<HTMLInputElement>('#q-spread_bps')!.placeholder
  }

  it('shows the model\'s default for a blank input where the object is sent as it is', () => {
    expect(placeholder()).toBe('10')
  })

  it('shows the field\'s default where the form sends pruned values, which fill it in', () => {
    expect(placeholder(new Map([[PRUNED_FORM, true]]))).toBe('20')
  })

  it('shows the field\'s default in a kind\'s form, which sends pruned values', async () => {
    target = document.createElement('div')
    document.body.appendChild(target)
    const kind = { kind: 'k', doc: '', schema: { properties: {} } } as unknown as StackKind
    new KindParams({ target, props: { kind, fields: [quote], values: {} } })
    await tick()
    expect(target.querySelector<HTMLInputElement>('#kp-quote-spread_bps')!.placeholder).toBe('20')
  })
})

describe('a list of a tagged union', () => {
  const makers = fieldOf(hedgeGroupSchema, 'makers')

  function mountUnion(value: unknown, issues: Record<string, string> = {}) {
    target = document.createElement('div')
    document.body.appendChild(target)
    const changes: unknown[] = []
    const row = new FieldRow({ target, props: { field: makers, id: 'mk', value, issues, path: 'makers' } })
    row.$on('change', e => changes.push(e.detail))
    return { row, changes }
  }

  /** The variant picker of row `i`: its segments' labels and the one picked. */
  function picker(i: number) {
    const segs = [...rows()[i].querySelectorAll<HTMLButtonElement>('.ol-hdr [role="radio"]')]
    return { labels: segs.map(s => s.textContent), on: segs.find(s => s.getAttribute('aria-checked') === 'true')?.textContent, segs }
  }

  function keys(i: number): string[] {
    return [...rows()[i].querySelectorAll('.ol-fields .field label.fl, .ol-fields .fc-chip > input')].map(l => (l.getAttribute('for') ?? l.id).replace(/^mk-\d+-/, ''))
  }

  /** Row `i`'s input for `key`, or null. */
  function inputOf(i: number, key: string): HTMLInputElement | null {
    return rows()[i].querySelector<HTMLInputElement>(`input[id$="-${key}"]`)
  }

  it('picks each item\'s process and shows that variant\'s fields', async () => {
    mountUnion([
      { process: 'dydx-market-maker', market: 'dydx::BTC-USD', max_long_inflight_notional: '500' },
      { process: 'spread-maker', market: 'hl::BTC' },
    ])
    await tick()
    expect(picker(0)).toMatchObject({ labels: ['Market maker', 'dYdX market maker', 'Spread maker'], on: 'dYdX market maker' })
    expect(keys(0)).toContain('max_long_inflight_notional')
    expect(keys(0)).not.toContain('order_notional')
    expect(keys(0)).not.toContain('process')
    expect(keys(1)).toContain('order_notional')
    expect(inputOf(0, 'max_long_inflight_notional')!.value).toBe('500')
    expect(target.textContent).not.toContain('Kept as is')
  })

  it('switches a variant keeping the shared fields, and sends the tag in every item', async () => {
    const { changes } = mountUnion([{ process: 'market-maker', market: 'hl::BTC', max_order_notional: '100', sell: false }])
    await tick()
    picker(0).segs[2].click()
    await tick()
    expect(changes.at(-1)).toEqual([{ process: 'spread-maker', market: 'hl::BTC', sell: false }])
    expect(picker(0).on).toBe('Spread maker')
    expect(keys(0)).toContain('order_notional')
    expect(inputOf(0, 'max_order_notional')).toBeNull()
    input(inputOf(0, 'order_notional')!, '50')
    expect(changes.at(-1)).toEqual([{ process: 'spread-maker', market: 'hl::BTC', sell: false, order_notional: '50' }])
  })

  it('starts a new item on the first variant, sent once something else is set', async () => {
    const { changes } = mountUnion([])
    await tick()
    target.querySelector<HTMLButtonElement>('.ol > div:last-child button')!.click()
    await tick()
    expect(picker(0).on).toBe('Market maker')
    picker(0).segs[1].click()
    await tick()
    expect(changes.at(-1)).toEqual([])
    input(inputOf(0, 'market')!, 'dydx::ETH-USD')
    expect(changes.at(-1)).toEqual([{ process: 'dydx-market-maker', market: 'dydx::ETH-USD' }])
  })

  it('shows each issue on its input, the variant\'s in the loc', async () => {
    mountUnion([{ process: 'market-maker' , market: 'x' }, { process: 'spread-maker', market: 'y' }], {
      'makers.0.market-maker.max_order_notional': 'Field required',
      'makers.1.spread-maker': 'Value error, needs a floor',
    })
    await tick()
    const err = (i: number) => [...rows()[i].querySelectorAll('.ferr')].map(e => e.textContent)
    expect(err(0)).toEqual(['Field required'])
    expect(inputOf(0, 'max_order_notional')!.classList.contains('invalid')).toBe(true)
    expect(err(1)).toEqual(['Value error, needs a floor'])
  })
})

describe('FieldInput, a tagged union', () => {
  /** `leg: A | B | None = None`, discriminated by `kind`. */
  const leg = fieldOf({
    $defs: {
      A: { title: 'A', type: 'object', properties: { kind: { const: 'a' }, size: { type: 'integer', default: 1 } }, required: ['kind'] },
      B: { title: 'B', type: 'object', properties: { kind: { const: 'b' }, size: { type: 'integer', default: 1 }, venue: { type: 'string' } }, required: ['kind', 'venue'] },
    },
    properties: {
      leg: { anyOf: [{ oneOf: [{ $ref: '#/$defs/A' }, { $ref: '#/$defs/B' }], discriminator: { propertyName: 'kind' } }, { type: 'null' }], default: null },
    },
  }, 'leg')

  it('picks a variant, keeps the shared fields on a switch, and offers None', async () => {
    target = document.createElement('div')
    document.body.appendChild(target)
    const changes: unknown[] = []
    const fi = new FieldInput({ target, props: { field: leg, id: 'leg', value: null, issues: { 'leg.b.venue': 'Field required' }, path: 'leg' } })
    fi.$on('change', e => changes.push(e.detail))
    await tick()
    const segs = () => [...target.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
    expect(segs().map(s => s.textContent)).toEqual(['None', 'A', 'B'])
    expect(target.querySelector('#leg-size')).toBeNull()
    segs()[1].click()
    await tick()
    input(target.querySelector('#leg-size')!, '3')
    expect(changes.at(-1)).toEqual({ kind: 'a', size: 3 })
    segs()[2].click()
    await tick()
    expect(changes.at(-1)).toEqual({ kind: 'b', size: 3 })
    expect(target.querySelector('#leg-venue')!.classList.contains('invalid')).toBe(true)
    segs()[0].click()
    expect(changes.at(-1)).toBeNull()
  })
})

describe('a nested model of many optional fields', () => {
  const props = Object.fromEntries(Array.from({ length: 8 }, (_, i) => [`k${i}`, { type: 'integer', default: i }]))
  const schema = {
    $defs: { P: { type: 'object', properties: props } },
    type: 'object',
    properties: { params: { $ref: '#/$defs/P', default: {} } },
  }
  const params = fieldOf(schema, 'params')

  function fold(value: unknown, issues: Record<string, string> = {}) {
    target = document.createElement('div')
    document.body.appendChild(target)
    const changes: unknown[] = []
    const fi = new FieldInput({ target, props: { field: params, id: 'p', value, issues, path: 'params' } })
    fi.$on('change', e => changes.push(e.detail))
    return { details: target.querySelector('details')!, changes, fi }
  }

  /** The keys of the inputs in sight: outside the expander, or in it once it is open. */
  function shown(): string[] {
    return [...target.querySelectorAll<HTMLInputElement>('input[id^="p-"]')]
      .filter(i => !i.closest('details') || i.closest('details')!.open)
      .map(i => i.id.slice(2))
  }

  it('folds away while it is all defaults', () => {
    const { details } = fold({})
    expect(details.open).toBe(false)
    expect(details.querySelector('summary')!.textContent).toBe('8 optional settings · defaults')
    expect(shown()).toEqual([])
  })

  it('shows only what is set, the rest behind one expander', async () => {
    const { details, changes } = fold({ k1: 5, k3: 3 })
    // k3 is at its default (3): it isn't set.
    expect(shown()).toEqual(['k1'])
    expect(details.open).toBe(false)
    expect(details.querySelector('summary')!.textContent).toBe('7 optional settings · defaults')
    details.open = true
    details.dispatchEvent(new Event('toggle'))
    await tick()
    expect(shown()).toEqual(['k1', 'k0', 'k2', 'k3', 'k4', 'k5', 'k6', 'k7'])
    // A field edited in the expander stays where it is; the summary counts it.
    input(target.querySelector('#p-k4')!, '9')
    await tick()
    expect(changes.at(-1)).toEqual({ k1: 5, k3: 3, k4: 9 })
    expect(details.querySelector('#p-k4')).not.toBeNull()
    expect(details.querySelector('summary')!.textContent).toBe('7 optional settings · 1 set')
    // Clearing a field in sight leaves it in sight.
    input(target.querySelector('#p-k1')!, '')
    await tick()
    expect(changes.at(-1)).toEqual({ k3: 3, k4: 9 })
    expect(details.querySelector('#p-k1')).toBeNull()
    expect(target.querySelector('#p-k1')).not.toBeNull()
  })

  it('always shows a field with an issue, without opening the rest', async () => {
    const { details, fi } = fold({}, { 'params.k2': 'Input should be a valid integer' })
    await tick()
    expect(shown()).toEqual(['k2'])
    expect(details.open).toBe(false)
    expect(target.querySelector('.ferr')!.textContent).toBe('Input should be a valid integer')
    expect(details.querySelector('summary')!.textContent).toBe('7 optional settings · defaults')
    // An issue found later brings its field into sight too.
    fi.$set({ issues: { 'params.k5': 'Too big' } })
    await tick()
    expect(shown()).toEqual(['k2', 'k5'])
  })

  it('opens on unfinished text in a folded input, so it stays in sight', async () => {
    const { details } = fold({})
    details.open = true
    details.dispatchEvent(new Event('toggle'))
    await tick()
    input(target.querySelector('#p-k6')!, '-')
    await tick()
    details.open = false
    details.dispatchEvent(new Event('toggle'))
    await tick()
    expect(target.querySelector<HTMLInputElement>('#p-k6')!.value).toBe('-')
  })
})

describe('the order and controls of an item\'s fields', () => {
  const makers = fieldOf(hedgeGroupSchema, 'makers')

  function mountMakers(value: unknown, issues: Record<string, string> = {}) {
    target = document.createElement('div')
    document.body.appendChild(target)
    const changes: unknown[] = []
    const row = new FieldRow({ target, props: { field: makers, id: 'mk', value, issues, path: 'makers' } })
    row.$on('change', e => changes.push(e.detail))
    return { changes }
  }

  it('puts what must be filled in first, then the optional inputs, then the groups', async () => {
    mountMakers([{ process: 'market-maker', market: 'hl::BTC' }])
    await tick()
    const variant = makers.union!.variants[0].fields
    const ids = [...target.querySelectorAll('.ol-fields .fgr > .fc')].map(grid =>
      [...grid.querySelectorAll(':scope > .field > .f-top label.fl, :scope > .fc-toggles input')].map(l => (l.getAttribute('for') ?? l.id).replace(/^mk-\d+-/, '')))
    const scalar = (f: FormField) => !f.fields && !f.union
    expect(ids[0]).toEqual(variant.filter(f => scalar(f) && f.required).map(f => f.key))
    expect(ids[1]).toEqual(variant.filter(f => scalar(f) && !f.required).map(f => f.key))
    expect(ids[2] ?? []).toEqual(variant.filter(f => !scalar(f)).map(f => f.key))
    expect(target.querySelectorAll('.ol-fields .fgr > .fc.quiet')).toHaveLength(1)
  })

  it('pairs buy and sell as two chips that send what a toggle sends', async () => {
    const { changes } = mountMakers([{ process: 'market-maker', market: 'hl::BTC' }], { 'makers.0.market-maker.sell': 'Input should be a valid boolean' })
    await tick()
    const pair = target.querySelector('.fc-pair')!
    const boxes = [...pair.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')]
    expect(boxes.map(b => b.id.replace(/^mk-\d+-/, ''))).toEqual(['buy', 'sell'])
    // Left alone, each follows its default (true).
    expect(boxes.map(b => b.checked)).toEqual([true, true])
    expect(pair.parentElement!.querySelector('.ferr')!.textContent).toBe('Sell: Input should be a valid boolean')
    boxes[1].click()
    await tick()
    expect(changes.at(-1)).toEqual([{ process: 'market-maker', market: 'hl::BTC', sell: false }])
  })

  it('labels the pair of sides, and marks no group as required', async () => {
    mountMakers([{ process: 'market-maker', market: 'hl::BTC' }])
    await tick()
    expect(target.querySelector('.fc-toggles > .fc-lbl')!.textContent).toBe('Sides')
    expect(target.querySelector('.fc-pair')!.getAttribute('aria-label')).toBe('Sides')
    // An input that must be filled in keeps its mark; a group's heading has none.
    expect(target.querySelector('.ol-fields .field:not(.group) .fl-req')).not.toBeNull()
    expect(target.querySelector('.fl-group .fl-req')).toBeNull()
  })

  it('names the rows and the add button after the list', async () => {
    mountMakers([{ process: 'market-maker', market: 'hl::BTC' }])
    await tick()
    expect(target.querySelector('.ol-n')!.textContent).toBe('maker 1')
    expect(target.querySelector('.ol > div:last-child button')!.textContent).toBe('+ Add maker')
  })
})

describe('an enum', () => {
  const mode: FormField = { key: 'refresh_mode', title: 'Requote Mode', type: 'enum', enum: ['cancel_place', 'replace'], default: 'cancel_place', required: false }

  it('is a segmented control, never a native select, and sends the value picked', async () => {
    target = document.createElement('div')
    document.body.appendChild(target)
    const changes: unknown[] = []
    const fi = new FieldInput({ target, props: { field: mode, id: 'm' } })
    fi.$on('change', e => changes.push(e.detail))
    expect(target.querySelector('select')).toBeNull()
    const segs = [...target.querySelectorAll<HTMLButtonElement>('#m [role="radio"]')]
    expect(segs.map(s => s.textContent)).toEqual(['cancel place', 'replace'])
    expect(segs.map(s => s.title)).toEqual(['cancel_place', 'replace'])
    // Unset, it shows its default.
    expect(segs.map(s => s.getAttribute('aria-checked'))).toEqual(['true', 'false'])
    segs[1].click()
    await tick()
    expect(changes).toEqual(['replace'])
    expect(segs.map(s => s.getAttribute('aria-checked'))).toEqual(['false', 'true'])
  })

  it('sends an enum of numbers as text, as the select it replaced did, and shows it picked', async () => {
    target = document.createElement('div')
    document.body.appendChild(target)
    const changes: unknown[] = []
    const rounds: FormField = { key: 'rounds', title: 'Rounds', type: 'enum', enum: [1, 2, 3], default: 2, required: false }
    const fi = new FieldInput({ target, props: { field: rounds, id: 'r' } })
    fi.$on('change', e => changes.push(e.detail))
    const segs = [...target.querySelectorAll<HTMLButtonElement>('#r [role="radio"]')]
    expect(segs.map(s => s.getAttribute('aria-checked'))).toEqual(['false', 'true', 'false'])
    segs[0].click()
    await tick()
    expect(changes).toEqual(['1'])
    expect(segs.map(s => s.getAttribute('aria-checked'))).toEqual(['true', 'false', 'false'])
    // The one picked again sends nothing.
    segs[0].click()
    await tick()
    expect(changes).toEqual(['1'])
  })

  it('offers None for one that defaults to it, sent as a blank', async () => {
    target = document.createElement('div')
    document.body.appendChild(target)
    const changes: unknown[] = []
    const fi = new FieldInput({ target, props: { field: { ...mode, default: null }, id: 'm', value: 'replace' } })
    fi.$on('change', e => changes.push(e.detail))
    const segs = [...target.querySelectorAll<HTMLButtonElement>('#m [role="radio"]')]
    expect(segs.map(s => s.textContent)).toEqual(['None', 'cancel place', 'replace'])
    segs[0].click()
    expect(changes).toEqual([''])
  })
})

describe('what shows under an input', () => {
  const floor: FormField = { key: 'long_edge_bps', title: 'Long Floor Bps', type: 'number', decimal: true, enum: [], default: undefined, required: true, description: 'Least edge of a buy, in bps (`long_pnl` = bps / 1e4)' }
  const cap: FormField = { key: 'max_long_notional', title: 'Max Long Notional', type: 'number', decimal: true, enum: [], default: '0', required: false, description: 'Largest long the task may open; 0 only closes a short' }

  function mountRows(issues: Record<string, string> = {}) {
    target = document.createElement('div')
    target.className = 'fgrid'
    document.body.appendChild(target)
    new FieldRow({ target, props: { field: floor, id: 'a-floor', value: '2', issues, path: 'floor' } })
    // As its form does: the value sent comes back as the field's.
    const row = new FieldRow({ target, props: { field: cap, id: 'a-cap', path: 'cap' } })
    row.$on('change', e => row.$set({ value: e.detail }))
  }
  const about = () => [...target.querySelectorAll('.f-bot > .about')]

  it('describes the one field last typed in, in the flow, its code without backticks', async () => {
    mountRows()
    await tick()
    expect(about()).toHaveLength(0)
    target.querySelector<HTMLInputElement>('#a-floor')!.dispatchEvent(new FocusEvent('focusin', { bubbles: true }))
    await tick()
    expect(about()).toHaveLength(1)
    expect(about()[0].textContent).toBe('Least edge of a buy, in bps (long_pnl = bps / 1e4)')
    expect(about()[0].querySelector('code')!.textContent).toBe('long_pnl')
    expect(getComputedStyle(about()[0]).position).not.toBe('absolute')
    // It stays when the focus leaves for a button, and moves on with the next field.
    target.querySelector<HTMLInputElement>('#a-floor')!.dispatchEvent(new FocusEvent('focusout', { bubbles: true }))
    await tick()
    expect(about()).toHaveLength(1)
    target.querySelector<HTMLInputElement>('#a-cap')!.dispatchEvent(new FocusEvent('focusin', { bubbles: true }))
    await tick()
    expect(about()).toHaveLength(1)
    expect(about()[0].closest('.field')!.querySelector('input')!.id).toBe('a-cap')
  })

  it('leaves the line to an issue', async () => {
    mountRows({ floor: 'Input should be greater than 0' })
    target.querySelector<HTMLInputElement>('#a-floor')!.dispatchEvent(new FocusEvent('focusin', { bubbles: true }))
    await tick()
    expect(about()).toHaveLength(0)
    expect(target.querySelector('.ferr')!.textContent).toBe('Input should be greater than 0')
  })

  it('says what a 0 does while the value, or the default a blank takes, is 0', async () => {
    mountRows()
    await tick()
    const note = () => target.querySelector('.fnote')?.textContent
    expect(note()).toBe('Only closes a short')
    input(target.querySelector('#a-cap')!, '5000')
    await tick()
    expect(note()).toBeUndefined()
    input(target.querySelector('#a-cap')!, '')
    await tick()
    expect(note()).toBe('Only closes a short')
  })
})
