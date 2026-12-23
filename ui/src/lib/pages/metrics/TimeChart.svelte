<!-- One series over time (uPlot, a canvas): a counter as a rate, a gauge as a line over its lowest to highest, a
     histogram as p50, p90 and p99, with its limits as dashed lines. The line above the plot names the lines, and
     reads their values at the pointer (mouse, touch or the arrow keys): the figure of now is the page's, over the
     chart, and a second one of another window would only contradict it. Dragging across the plot zooms in. New
     points extend it in place; it is rebuilt only for another kind of metric, a new width or the other colour mode. -->
<script lang="ts">
  import { onDestroy, onMount } from 'svelte'
  import uPlot from 'uplot'
  import 'uplot/dist/uPlot.min.css'
  import type { HistoryPoint, MetricDecl } from '$lib/metrics'
  import { fmtStat, headline, limitsOf, pinnedX, pointValue, scaleOf, ticksOf } from '$lib/metricsData'
  import type { Parts, Period } from '$lib/metricsData'
  import { mode } from '$lib/theme'
  import { phone } from '$lib/ui/motion'

  /** The metric, with the bands of the series drawn */
  export let decl: MetricDecl
  export let points: HistoryPoint[]
  /** Seconds per point */
  export let step: number
  /** The span asked for (epoch s): the time axis covers it even where the data starts later */
  export let from: number
  export let to: number
  export let quote: string | null = null
  /** The period a rate reads in, where the page around the chart reads it in one; its own best otherwise */
  export let period: Period | undefined = undefined
  /** What is drawn, for screen readers: "Spread of watch/sol" */
  export let label: string

  /** `tone` is the token of a line's colour, where the lines of one chart must be told apart; blue otherwise */
  type Line = { label: string, of: (p: HistoryPoint) => number | null, alpha: number, width: number, hidden?: boolean, tone?: string }

  const height = phone() ? 200 : 260
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
  const pad = (n: number) => String(n).padStart(2, '0')

  let el: HTMLDivElement
  let chart: uPlot | null = null
  let width = 0
  /** The point under the pointer; null reads nothing */
  let at: number | null = null
  /** The pointer is the keyboard: its reading is announced */
  let keyed = false
  let zoomed = false
  let pinned = false

  $: bool = decl.unit === 'bool'
  /** How the plotted values read: a yes/no gauge is drawn as the share of time it held. */
  $: shape = bool ? { kind: decl.kind, unit: 'ratio' as const, bands: null } : decl
  $: lines = linesOf(decl, step)
  $: data = columns(points, lines)
  $: scale = scaleOf(shape, data.slice(1).flat(), quote, period)
  $: limits = bool ? [] : limitsOf(decl.bands).flatMap(l => (decl.bands?.abs ? [l, { ...l, at: -l.at }] : [l]))

  function linesOf(d: MetricDecl, secs: number): Line[] {
    if (d.kind === 'counter') return [{ label: 'rate', of: p => pointValue(p, 'rate', secs), alpha: 1, width: 1.5 }]
    if (d.kind === 'histogram') {
      return [
        // Three hues, none of them a status colour: the limits are drawn in yellow and red.
        { label: 'p50', of: p => p[6], alpha: 0.75, width: 1, tone: '--muted' },
        { label: 'p90', of: p => p[7], alpha: 0.9, width: 1, tone: '--purple' },
        { label: 'p99', of: p => p[8], alpha: 1, width: 1.5 },
      ]
    }
    const main = headline(d) === 'max' ? 'max' : 'mean'
    return [
      { label: d.unit === 'bool' ? 'share of time' : main === 'max' ? 'highest' : 'average', of: p => pointValue(p, main, secs), alpha: 1, width: 1.5 },
      { label: 'highest', of: p => p[4], alpha: 0, width: 0, hidden: true },
      { label: 'lowest', of: p => p[3], alpha: 0, width: 0, hidden: true },
    ]
  }

  /**
   * The points with their gaps made explicit: empty windows are not stored, so a counter gets a zero (no events)
   * and the rest a null, which breaks the line.
   */
  function columns(ps: HistoryPoint[], ls: Line[]): (number | null)[][] {
    const rows: (HistoryPoint | [number, null])[] = []
    const zero = (ts: number): HistoryPoint => [ts, 1, 0, 0, 0, 0, null, null, null]
    // A gap is long against the window and the series' own cadence (a gauge set every 30 s is not sparse).
    const gaps = ps.slice(1).map((p, i) => p[0] - ps[i][0]).sort((a, b) => a - b)
    const cadence = gaps.length ? gaps[Math.floor(gaps.length / 2)] : step
    const limit = Math.max(step * 1.5, decl.kind === 'counter' ? 0 : cadence * 2.5)
    for (const p of ps) {
      const prev = rows.length ? rows[rows.length - 1][0] : null
      if (prev !== null && p[0] - prev > limit) {
        if (decl.kind === 'counter') {
          rows.push(zero(prev + step))
          if (p[0] - step > prev + step) rows.push(zero(p[0] - step))
        } else rows.push([prev + step, null])
      }
      rows.push(p)
    }
    return [rows.map(p => p[0]), ...ls.map(l => rows.map(p => (p.length === 2 ? null : l.of(p))))]
  }

  /** A token's colour, for the canvas. */
  function css(name: string): string {
    return getComputedStyle(el).getPropertyValue(name).trim()
  }
  /** A colour at some opacity. */
  function fade(colour: string, a: number): string {
    return `color-mix(in srgb, ${colour} ${a * 100}%, transparent)`
  }

  /** The data's range, stretched to a limit that is near, to 0 for counters, shares and memory. */
  function yRange(_u: uPlot, min: number | null, max: number | null): uPlot.Range.MinMax {
    let lo = min ?? 0, hi = max ?? 1
    for (const l of limits) if (Math.abs(l.at) <= Math.abs(hi) * 2 && l.at >= lo - (hi - lo)) { lo = Math.min(lo, l.at); hi = Math.max(hi, l.at) }
    if (decl.kind === 'counter' || bool || decl.unit === 'bytes') lo = Math.min(lo, 0)
    if (bool) hi = Math.max(hi, 1)
    const room = (hi - lo) * 0.1 || Math.abs(hi) * 0.1 || 1
    return [lo === 0 ? 0 : lo - room, hi + room]
  }
  /** The span asked for, widened to any data outside it. */
  function xRange(_u: uPlot, min: number | null, max: number | null): uPlot.Range.MinMax {
    return [Math.min(from, min ?? from), Math.max(to, max ?? to)]
  }

  /** Time ticks: the hour and minute, the day where a tick is midnight or the ticks are days. */
  function timeTicks(splits: number[], incr: number): string[] {
    return splits.map(ts => {
      const d = new Date(ts * 1000)
      const midnight = d.getHours() + d.getMinutes() + d.getSeconds() === 0
      if (incr >= 86400 || midnight) return `${d.getDate()} ${MONTHS[d.getMonth()]}`
      return `${pad(d.getHours())}:${pad(d.getMinutes())}${incr < 60 ? `:${pad(d.getSeconds())}` : ''}`
    })
  }
  /**
   * A value as it is read: a rate in the axis's period, the rest in the unit that suits the value itself
   * (3.47 ms beside 228 ms, on an axis in seconds).
   */
  function read(v: number | null | undefined): Parts {
    if (v === null || v === undefined) return { n: '–', u: '' }
    return decl.kind === 'counter' ? { n: scale.n(v), u: scale.unit } : fmtStat(v, shape, undefined, quote)
  }
  /** A limit's name and value, over the plot at the left end of its line. */
  function limitLabels(u: uPlot) {
    const ctx = u.ctx, { left, top, height: h } = u.bbox
    const px = devicePixelRatio
    ctx.save()
    ctx.font = `${10.5 * px}px ${css('--font-data')}`
    ctx.textBaseline = 'bottom'
    ctx.lineJoin = 'round'
    ctx.lineWidth = 4 * px
    ctx.strokeStyle = css('--bg')
    ctx.fillStyle = css('--muted')
    /** Where the names already drawn are: one whose line is close to another's goes beside it, not over it */
    const drawn: { y: number, end: number }[] = []
    for (const l of limits) {
      const y = Math.round(u.valToPos(l.at, 'y', true))
      if (y < top || y > top + h) continue
      // As the page writes the limit over the chart, where it reads a rate in a set period.
      const p = period && decl.kind === 'counter' ? fmtStat(Math.abs(l.at), decl, period, quote) : read(Math.abs(l.at))
      const text = `${l.state} ${p.n}${p.u ? ` ${p.u}` : ''}`
      const x = Math.max(left + 4 * px, ...drawn.filter(d => Math.abs(d.y - y) < 14 * px).map(d => d.end + 12 * px))
      ctx.strokeText(text, x, y - 3 * px)
      ctx.fillText(text, x, y - 3 * px)
      drawn.push({ y, end: x + ctx.measureText(text).width })
    }
    ctx.restore()
  }

  function build() {
    chart?.destroy()
    chart = null
    if (!el || !width) return
    const [ink, rule, blue, ground] = [css('--muted-2'), css('--border'), css('--blue'), css('--bg')]
    const font = `11px ${css('--font-data')}`
    const axis = { stroke: ink, font, grid: { stroke: fade(rule, 0.6), width: 1 }, ticks: { show: false } }
    const pin = pinnedX(data[0].length, from, to)
    pinned = !!pin
    const gauge = decl.kind === 'gauge'
    let labels = new Map<number, string>()
    const opts: uPlot.Options = {
      width, height,
      padding: [10, 0, 0, 8],
      legend: { show: false },
      cursor: {
        y: false, drag: { x: true, y: false },
        // A gauge's lowest and highest have no marker: the line above the plot reads them.
        points: {
          size: 8, width: 2,
          stroke: (_u, i) => (lines[i - 1]?.hidden ? 'transparent' : ground),
          fill: (_u, i) => (lines[i - 1]?.hidden ? 'transparent' : fade(lines[i - 1]?.tone ? css(lines[i - 1].tone as string) : blue, lines[i - 1]?.alpha ?? 1)),
        },
      },
      scales: { x: pin ? { time: true, auto: false, min: pin[0], max: pin[1] } : { time: true, range: xRange }, y: { range: yRange } },
      series: [{}, ...lines.map((l): uPlot.Series => ({
        label: l.label,
        stroke: l.hidden ? 'transparent' : fade(l.tone ? css(l.tone) : blue, l.alpha),
        width: l.width,
        fill: decl.kind === 'counter' ? fade(blue, 0.1) : undefined,
        paths: decl.kind === 'counter' ? uPlot.paths.stepped!({ align: 1 }) : undefined,
        // A lone point draws no line: it shows as a marker.
        points: { show: data[0].length <= 1 && !l.hidden, size: 7, fill: l.tone ? css(l.tone) : blue },
      }))],
      bands: gauge && !bool ? [{ series: [2, 3], fill: fade(blue, 0.12) }] : [],
      axes: [
        // A label that would start left of the chart is cut there: that tick has none.
        { ...axis, size: 28, values: (u, splits, _i, _space, incr) => timeTicks(splits, incr).map((t, i) => (u.valToPos(splits[i], 'x') + 8 < t.length * 3.4 ? '' : t)) },
        {
          ...axis, side: 1, size: 64,
          splits: (_u, _i, min, max) => {
            const ticks = ticksOf(min, max, scale.mul, phone() ? 3 : 4)
            labels = new Map(ticks.map(t => [t.at, t.label]))
            return ticks.map(t => t.at)
          },
          // The unit once, on the top tick.
          values: (_u, splits) => splits.map((v, i) => `${labels.get(v) ?? ''}${scale.unit && i === splits.length - 1 ? ` ${scale.unit}` : ''}`),
        },
      ],
      hooks: {
        setCursor: [u => { at = u.cursor.idx ?? null }],
        setSelect: [u => { if (u.select.width > 0) zoomed = true }],
        // The limits, under the data: a dashed line each. Their names go over it.
        drawAxes: [u => {
          const ctx = u.ctx, { left, top, width: w, height: h } = u.bbox
          const px = devicePixelRatio
          ctx.save()
          ctx.beginPath(); ctx.rect(left, top, w, h); ctx.clip()
          ctx.lineWidth = px
          for (const l of limits) {
            const y = Math.round(u.valToPos(l.at, 'y', true))
            if (y < top || y > top + h) continue
            ctx.setLineDash([6 * px, 4 * px])
            ctx.strokeStyle = fade(css(l.state === 'bad' ? '--red' : '--yellow'), 0.75)
            ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + w, y); ctx.stroke()
          }
          ctx.restore()
        }],
        draw: [limitLabels],
      },
    }
    chart = new uPlot(opts, data as uPlot.AlignedData, el)
    if (pin) chart.setScale('x', { min: pin[0], max: pin[1] })
    // Touch: uPlot follows the mouse only. A finger moved across the plot reads it; up and down still scrolls the page.
    chart.over.addEventListener('pointerdown', touch)
    chart.over.addEventListener('pointermove', touch)
    chart.over.addEventListener('mouseleave', afterTap)
  }

  /** Where a finger last was, and when */
  let finger: { left: number, top: number, at: number } | null = null
  function touch(e: PointerEvent) {
    if (e.pointerType === 'mouse' || !chart) return
    const box = chart.over.getBoundingClientRect()
    keyed = false
    finger = { left: e.clientX - box.left, top: e.clientY - box.top, at: e.timeStamp }
    chart.setCursor(finger)
  }
  /** A tap ends in a made-up mouse leaving, which would drop the reading the tap asked for: it is put back. */
  function afterTap(e: MouseEvent) {
    const was = finger
    if (was && e.timeStamp - was.at < 1000) setTimeout(() => chart?.setCursor(was))
  }

  /** Left and Right move the reading a point (ten with Shift), Home and End jump, Esc lets go. */
  function onKey(e: KeyboardEvent) {
    if (!chart) return
    const xs = data[0] as number[]
    const last = xs.length - 1
    const move = e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 1 : 0
    let i: number
    if (move) i = Math.max(0, Math.min(last, (at ?? (move < 0 ? last + 1 : -1)) + move * (e.shiftKey ? 10 : 1)))
    else if (e.key === 'Home') i = 0
    else if (e.key === 'End') i = last
    else if (e.key === 'Escape' && at !== null) { e.stopPropagation(); chart.setCursor({ left: -10, top: -10 }); return }
    else return
    e.preventDefault()
    keyed = true
    chart.setCursor({ left: chart.valToPos(xs[i], 'x'), top: height / 2 })
  }

  function resetZoom() {
    zoomed = false
    chart?.setData(data as uPlot.AlignedData)
  }

  // New points go into the chart that is there. Crossing the one-point mark changes the time axis: then it is rebuilt.
  $: if (chart && data) {
    if (pinned !== !!pinnedX(data[0].length, from, to) || (pinned && data[0].length)) build()
    else if (zoomed) {
      const { min, max } = chart.scales.x
      chart.setData(data as uPlot.AlignedData, false)
      if (min != null && max != null) chart.setScale('x', { min, max })
    } else chart.setData(data as uPlot.AlignedData)
  }
  // Another kind of metric has other lines.
  $: if (chart && lines) rebuildFor(`${decl.id}|${decl.kind}`)
  let builtFor = ''
  function rebuildFor(key: string) {
    if (builtFor && builtFor !== key) { zoomed = false; build() }
    builtFor = key
  }
  $: if (el && width) resize(width)
  let sizedFor = 0
  function resize(w: number) {
    if (chart && sizedFor === w) return
    sizedFor = w
    if (chart) chart.setSize({ width: w, height })
    else build()
  }

  let ro: ResizeObserver | null = null
  let first = true
  // The canvas takes its colours when it is built: the other mode needs them again.
  const unsub = mode.subscribe(() => { if (first) first = false; else setTimeout(() => chart && build()) })
  onMount(() => {
    ro = new ResizeObserver(([e]) => { width = Math.floor(e.contentRect.width) })
    ro.observe(el)
    // Tick labels drawn before the font arrived keep the fallback's widths.
    document.fonts?.ready.then(() => chart?.redraw(false))
  })
  onDestroy(() => { ro?.disconnect(); unsub(); chart?.destroy() })

  // The reading: at the pointer only.
  $: i = at !== null && at < data[0].length ? at : null
  $: when = i === null ? '' : stamp(data[0][i] as number)
  function stamp(ts: number): string {
    const d = new Date(ts * 1000)
    const time = `${pad(d.getHours())}:${pad(d.getMinutes())}${step < 60 ? `:${pad(d.getSeconds())}` : ''}`
    return to - from > 86400 ? `${d.getDate()} ${MONTHS[d.getMonth()]} ${time}` : time
  }
  $: stepText = step >= 3600 ? `${step / 3600} h` : step >= 60 ? `${step / 60} min` : `${step} s`
</script>

<div class="tc">
  <div class="read" aria-live={keyed ? 'polite' : 'off'}>
    <span class="when">{when}</span>
    {#each lines as l, n (l.label)}
      {#if !l.hidden}
        <span class="val">
          <span class="key" style:opacity={l.alpha} style:border-top-color={l.tone ? `var(${l.tone})` : undefined}></span><span class="k">{l.label}</span>
          {#if i !== null}{@const p = read(data[n + 1][i])}<span class="number">{p.n}{#if p.u}<span class="number-unit">{p.u}</span>{/if}</span>{/if}
        </span>
      {/if}
    {/each}
    {#if decl.kind === 'gauge' && !bool && i !== null && data[3][i] !== null && data[3][i] !== data[2][i]}
      <span class="val span"><span class="k">between</span><span class="number">{read(data[3][i]).n}</span><span class="k">and</span><span class="number">{read(data[2][i]).n}<span class="number-unit">{read(data[2][i]).u}</span></span></span>
    {/if}
    <span class="end">
      {#if zoomed}<button class="linkbtn" on:click={resetZoom}>Show the whole span</button>{/if}
      <span class="step">one point per {stepText}</span>
    </span>
  </div>
  <!-- The plot is read with the arrow keys: a picture that takes focus. -->
  <!-- svelte-ignore a11y-no-noninteractive-tabindex a11y-no-noninteractive-element-interactions -->
  <div
    class="plot" bind:this={el} style="height: {height}px" tabindex="0" role="img"
    aria-label="{label}. Left and Right read it point by point."
    on:keydown={onKey} on:blur={() => { keyed = false }}
  ></div>
</div>

<style>
  .read { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 16px; min-height: 24px; font-size: 12.5px; color: var(--muted); }
  .when { font-family: var(--font-data); font-variant-numeric: tabular-nums; color: var(--muted-2); min-width: 8ch; }
  .val { display: inline-flex; align-items: baseline; gap: 6px; }
  .key { width: 12px; height: 0; border-top: 2px solid var(--blue); align-self: center; }
  .val .number { color: var(--text); font-size: 13px; }
  .end { margin-left: auto; display: inline-flex; align-items: baseline; gap: 12px; }
  .step { font-size: 12px; color: var(--muted-2); }
  .plot { width: 100%; margin-top: 6px; border-radius: var(--radius); }
  .plot:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
  .plot :global(.u-over) { touch-action: pan-y; cursor: crosshair; }
  .plot :global(.u-select) { background: var(--accent-soft); }
  .plot :global(.u-cursor-x) { border-right: 1px solid var(--border-2); }
  @media (max-width: 768px) {
    .end { margin-left: 0; flex-basis: 100%; }
  }
</style>
