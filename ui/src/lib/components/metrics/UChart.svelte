<!-- The drawer's chart (uPlot, canvas): counters as a rate, gauges as a line over their min-max range,
     histograms as p50/p90/p99 lines; band zones shaded behind. Redrawn on theme change and resize. -->
<script lang="ts">
  import { onDestroy, onMount } from 'svelte'
  import uPlot from 'uplot'
  import 'uplot/dist/uPlot.min.css'
  import type { HistoryPoint, MetricDecl } from '$lib/metrics'
  import { fmtStat, fmtValue, headline, periodOf, pinnedX, pointValue, resolvedBands } from '$lib/metricsData'
  import type { ResolvedBands } from '$lib/metricsData'
  import { theme } from '$lib/theme'

  export let decl: MetricDecl
  export let points: HistoryPoint[]
  export let step: number
  export let height = 220
  /** The requested range (epoch s): the x axis spans it even where data starts later */
  export let from: number | undefined = undefined
  export let to: number | undefined = undefined

  let el: HTMLDivElement
  let chart: uPlot | null = null
  let width = 0

  function css(name: string): string {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || '#888'
  }
  /** A colour token at some opacity, for the canvas (which can't take color-mix everywhere). */
  function alpha(name: string, a: number): string {
    const c = css(name)
    const m = c.match(/^#([0-9a-f]{6})$/i)
    if (!m) return c
    const n = parseInt(m[1], 16)
    return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`
  }

  /**
   * Points with the gaps made explicit: empty windows aren't stored, so a counter
   * gets 0 rows (no events) and the rest a null row, which breaks the line.
   */
  function gapped(): (HistoryPoint | [number, null])[] {
    const out: (HistoryPoint | [number, null])[] = []
    const zero = (ts: number): HistoryPoint => [ts, 1, 0, 0, 0, 0, null, null, null]
    // A gap is long against the window and the series' own cadence (a gauge set every 30 s isn't sparse).
    const gaps = points.slice(1).map((p, i) => p[0] - points[i][0]).sort((a, b) => a - b)
    const cadence = gaps.length ? gaps[Math.floor(gaps.length / 2)] : step
    const limit = Math.max(step * 1.5, decl.kind === 'counter' ? 0 : cadence * 2.5)
    for (const p of points) {
      const prev = out.length ? out[out.length - 1][0] : null
      if (prev !== null && p[0] - prev > limit) {
        if (decl.kind === 'counter') {
          out.push(zero(prev + step))
          if (p[0] - step > prev + step) out.push(zero(p[0] - step))
        } else out.push([prev + step, null])
      }
      out.push(p)
    }
    return out
  }

  /** Columns for uPlot: x, then the kind's series. */
  function columns(): (number | null)[][] {
    const ps = gapped()
    const xs = ps.map(p => p[0])
    const val = (p: HistoryPoint | [number, null], f: (q: HistoryPoint) => number | null) => (p.length === 2 ? null : f(p))
    if (decl.kind === 'counter') return [xs, ps.map(p => val(p, q => pointValue(q, 'rate', step)))]
    if (decl.kind === 'histogram') return [xs, ...(['p50', 'p90', 'p99'] as const).map(on => ps.map(p => val(p, q => pointValue(q, on, step))))]
    const on = headline(decl) === 'max' ? 'max' : 'mean'
    return [xs, ps.map(p => val(p, q => pointValue(q, on, step))), ps.map(p => val(p, q => q[4])), ps.map(p => val(p, q => q[3]))]
  }

  /** One period for every rate on the chart (axis and legend), from the data's largest. */
  $: period = periodOf(Math.max(0, ...points.map(p => Math.abs(pointValue(p, 'rate', step) ?? 0))))

  function zones(b: ResolvedBands): [number, number, string][] {
    const big = 1e18
    const out: [number, number, string][] = b.worse === 'higher'
      ? [[b.warn, b.bad, alpha('--yellow', .1)], [b.bad, big, alpha('--red', .1)]]
      : [[b.bad, b.warn, alpha('--yellow', .1)], [-big, b.bad, alpha('--red', .1)]]
    // abs bands compare |value|: the zones mirror below 0.
    return b.abs ? [...out, ...out.map(([a, z, c]) => [-z, -a, c] as [number, number, string])] : out
  }
  /** Threshold lines: warn and bad, mirrored for abs bands. */
  function lines(b: ResolvedBands): [number, string][] {
    const out: [number, string][] = b.noWarn ? [[b.bad, '--red']] : [[b.warn, '--yellow'], [b.bad, '--red']]
    return b.abs ? [...out, ...out.map(([t, c]) => [-t, c] as [number, string])] : out
  }

  /** The data's range, stretched to show the warn line when it is near, and 0 for counters. */
  function yRange(_u: uPlot, min: number | null, max: number | null): uPlot.Range.MinMax {
    let lo = min ?? 0, hi = max ?? 1
    const w = decl.bands?.warn ?? decl.bands?.bad
    if (w !== undefined && w !== null && w <= hi * 2 && w >= lo - (hi - lo)) { lo = Math.min(lo, w); hi = Math.max(hi, w) }
    if (decl.kind === 'counter' || decl.unit === 'bool' || decl.unit === 'bytes') lo = Math.min(lo, 0)
    if (decl.unit === 'bool') hi = Math.max(hi, 1)
    const pad = (hi - lo) * 0.08 || Math.abs(hi) * 0.1 || 1
    return [lo === 0 ? 0 : lo - pad, hi + pad]
  }

  /** The requested range, widened to any data outside it (live windows append past `to`). */
  function xRange(_u: uPlot, min: number | null, max: number | null): uPlot.Range.MinMax {
    if (from === undefined || to === undefined) return [min ?? 0, max ?? 1]
    return [Math.min(from, min ?? from), Math.max(to, max ?? to)]
  }

  function fmtAxis(v: number): string {
    // A bool gauge charts its mean: the share of time it held, as a percentage.
    if (decl.unit === 'bool') return fmtValue(v, 'ratio')
    if (decl.kind !== 'counter') return fmtValue(v, decl.unit)
    const p = fmtStat(v, decl, period)
    return p.n + p.u
  }

  function build() {
    chart?.destroy()
    chart = null
    if (!el || !width) return
    const text3 = css('--text-3'), border = css('--border'), blue = css('--blue')
    const axis = { stroke: text3, grid: { stroke: border, width: 1 }, ticks: { stroke: border, width: 1 }, font: '10px ' + css('--mono'), size: 64 }
    const hist = decl.kind === 'histogram'
    const series: uPlot.Series[] = [{}]
    if (decl.kind === 'counter') {
      series.push({ label: 'rate', stroke: blue, width: 1.5, fill: alpha('--blue', .12), paths: uPlot.paths.stepped!({ align: 1 }) })
    } else if (hist) {
      series.push(
        { label: 'p50', stroke: css('--text'), width: 1.6 },
        { label: 'p90', stroke: css('--yellow'), width: 1.2 },
        { label: 'p99', stroke: css('--red'), width: 1.2, dash: [4, 3] },
      )
    } else {
      series.push(
        { label: decl.unit === 'bool' ? 'share of time' : 'value', stroke: blue, width: 1.6 },
        { label: 'max', stroke: 'transparent', width: 0 },
        { label: 'min', stroke: 'transparent', width: 0 },
      )
    }
    const data = columns()
    const pin = pinnedX(data[0].length, from, to)
    pinned = !!pin
    for (const s of series.slice(1)) {
      s.value = (_u: uPlot, v: number | null) => (v === null ? '—' : fmtAxis(v))
      // A lone point draws no line: show it as a marker.
      if (data[0].length <= 1) s.points = { show: true, size: 7 }
    }
    const b = resolvedBands(decl.bands)
    const opts: uPlot.Options = {
      width, height,
      padding: [8, 4, 0, 0],
      cursor: { points: { size: 6 }, drag: { x: true, y: false } },
      legend: { show: true, live: true },
      scales: { x: pin ? { time: true, auto: false, min: pin[0], max: pin[1] } : { time: true, range: xRange }, y: { range: yRange } },
      series,
      bands: !hist && decl.kind === 'gauge' ? [{ series: [2, 3], fill: alpha('--blue', .1) }] : [],
      axes: [
        { ...axis, size: 30 },
        { ...axis, values: (_u, vals) => vals.map(v => fmtAxis(v)) },
      ],
      hooks: {
        drawClear: [u => {
          if (!b) return
          const ctx = u.ctx, { left, width: w } = u.bbox
          const [lo, hi] = [u.scales.y.min ?? 0, u.scales.y.max ?? 1]
          for (const [a, z, color] of zones(b)) {
            const y1 = u.valToPos(Math.min(Math.max(z, lo), hi), 'y', true)
            const y2 = u.valToPos(Math.min(Math.max(a, lo), hi), 'y', true)
            if (Math.abs(y2 - y1) < 0.5) continue
            ctx.fillStyle = color
            ctx.fillRect(left, Math.min(y1, y2), w, Math.abs(y2 - y1))
          }
          ctx.save()
          ctx.setLineDash([3, 3])
          ctx.lineWidth = 1
          for (const [t, c] of lines(b)) {
            if (t < lo || t > hi) continue
            const y = u.valToPos(t, 'y', true)
            ctx.strokeStyle = alpha(c, .55)
            ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(left + w, y); ctx.stroke()
          }
          ctx.restore()
        }],
      },
    }
    chart = new uPlot(opts, data as uPlot.AlignedData, el)
    if (pin) chart.setScale('x', { min: pin[0], max: pin[1] })
  }

  let pinned = false
  // Crossing the one-point mark changes the x scale and the markers: rebuild, else just new data.
  $: if (chart && points) {
    const data = columns()
    if (pinned !== !!pinnedX(data[0].length, from, to) || (pinned && data[0].length)) build()
    else chart.setData(data as uPlot.AlignedData)
  }
  $: if (el && width) rebuild(width)
  let builtFor = 0
  function rebuild(w: number) {
    if (chart && builtFor === w) return
    builtFor = w
    if (chart) chart.setSize({ width: w, height })
    else build()
  }

  let ro: ResizeObserver | null = null
  const unsub = theme.subscribe(() => { if (chart) setTimeout(build) })
  onMount(() => {
    ro = new ResizeObserver(([e]) => { width = Math.floor(e.contentRect.width) })
    ro.observe(el)
  })
  onDestroy(() => { ro?.disconnect(); unsub(); chart?.destroy() })
</script>

<div class="uchart" class:gauge={decl.kind === 'gauge'} bind:this={el} style="min-height: {height + 30}px"></div>

<style>
  .uchart { width: 100%; }
  .uchart :global(.u-legend) { font-size: var(--fs-label); color: var(--text-2); text-align: left; margin-top: 2px; }
  .uchart :global(.u-legend .u-marker) { width: 10px; height: 3px; border-radius: 2px; }
  .uchart :global(.u-legend th) { font-weight: 500; }
  .uchart :global(.u-legend td) { font-family: var(--mono); }
  .uchart :global(.u-legend .u-series:first-child td) { color: var(--text-3); }
  .gauge :global(.u-legend .u-series:nth-child(n+3)) { display: none; }
  .uchart :global(.u-select) { background: var(--accent-dim); }
  .uchart :global(.u-cursor-x), .uchart :global(.u-cursor-y) { border-color: var(--border-strong) !important; }
</style>
