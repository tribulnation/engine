<!-- histogram: the buckets as bars, with pins at p50, p90 and p99. -->
<script lang="ts">
  import { bucketBars, bucketQuantile, edgeMark, fmtValue, synthBuckets } from '$lib/metricsData'
  import type { DiagramInput } from '$lib/metricsData'

  export let input: DiagramInput
  /** Taller bars without the caption, for the drawer's distribution */
  export let compact = false

  const W = 320, L = 12, R = 308
  $: H = compact ? 130 : 140
  $: base = H - 20
  /** Bars start under the three stacked pin labels */
  const TOP = 44
  $: ({ decl } = input)
  $: buckets = input.buckets ?? synthBuckets(input.value, decl.unit, decl.range)
  $: bars = bucketBars(buckets)
  $: top = Math.max(1, ...bars.map(b => b[2]))
  $: bw = bars.length ? (R - L) / bars.length : 0
  /** x of a value: bar index plus the fraction inside its bucket */
  function xOf(v: number): number {
    const i = bars.findIndex(b => v <= b[1])
    if (i < 0) return R
    const [lo, hi] = bars[i]
    return L + (i + Math.max(0, Math.min(1, hi === lo ? 1 : (v - lo) / (hi - lo)))) * bw
  }
  $: pins = (['p50', 'p90', 'p99'] as const).map(k => ({ k, v: input.quantiles?.[k] ?? bucketQuantile(buckets, { p50: 0.5, p90: 0.9, p99: 0.99 }[k]) }))
    .filter((p): p is { k: 'p50' | 'p90' | 'p99', v: number } => p.v !== null)
  /** One label per shown value: quantiles that read the same share it (`p90 · p99 32 ms`). */
  $: labels = pins.reduce<{ k: string, ks: string[], v: number }[]>((acc, p) => {
    const same = acc.find(a => fmtValue(a.v, decl.unit) === fmtValue(p.v, decl.unit))
    if (same) same.ks.push(p.k)
    else acc.push({ k: p.k, ks: [p.k], v: p.v })
    return acc
  }, [])
</script>

<svg viewBox="0 0 {W} {H}" role="img" aria-label="Distribution: {pins.map(p => `${p.k} ${edgeMark(p.v, decl.range)}${fmtValue(p.v, decl.unit)}`).join(', ')}">
  {#each bars as b, i}
    <rect class="bar" x={L + i * bw + 0.5} y={base - (b[2] / top) * (base - TOP)} width={Math.max(0.5, bw - 1)} height={(b[2] / top) * (base - TOP)} rx="1" />
  {/each}
  <line class="axis" x1={L} x2={R} y1={base} y2={base} />
  {#each labels as p, i}
    {@const px = xOf(p.v)}
    {@const y = 10 + i * 12}
    {@const right = px > R - 90}
    <line class="pin {p.ks[p.ks.length - 1]}" x1={px} x2={px} y1={y + 2} y2={base} />
    <text class="tick pin-lbl {p.ks[p.ks.length - 1]}" x={right ? px - 4 : px + 4} y={y + 3} text-anchor={right ? 'end' : 'start'}>{`${p.ks.join(' · ')} ${edgeMark(p.v, decl.range)}${fmtValue(p.v, decl.unit)}`}</text>
  {/each}
  {#if bars.length}
    <text class="tick" x={L} y={base + 14}>{fmtValue(bars[0][0], decl.unit)}</text>
    <text class="tick" x={R} y={base + 14} text-anchor="end">{fmtValue(bars[bars.length - 1][1], decl.unit)}</text>
  {/if}
</svg>
