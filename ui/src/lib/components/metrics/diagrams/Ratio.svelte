<!-- ratio(part, whole, window): the whole as a bar under a window bracket, filled by the part. -->
<script lang="ts">
  import { fmtValue, resolvedBands, thresholds } from '$lib/metricsData'
  import type { DiagramInput } from '$lib/metricsData'
  import { glide } from './motion'

  export let input: DiagramInput

  const W = 320, L = 24, R = 296, Y = 58, H = 18
  $: ({ value: v, decl, bindings } = input)
  $: frac = Math.max(0, Math.min(1, v))
  $: b = resolvedBands(decl.bands)
  const fill = glide(0)
  $: fill.set(frac)
  $: x = (f: number) => L + f * (R - L)
  $: band = b ? (b.worse === 'higher' ? (v >= b.bad ? 'bad' : v >= b.warn ? 'warn' : 'ok') : (v <= b.bad ? 'bad' : v <= b.warn ? 'warn' : 'ok')) : 'none'
</script>

<svg viewBox="0 0 {W} 130" role="img" aria-label="{bindings.part} over {bindings.whole}: {fmtValue(v, 'ratio')}">
  <path class="bracket" d="M{L} {Y - 10}v-6H{R}v6" />
  <text class="lbl" x={W / 2} y={Y - 22} text-anchor="middle">{bindings.window === 'now' ? 'right now' : `over ${bindings.window}`}</text>
  <rect class="track" x={L} y={Y} width={R - L} height={H} rx="3" />
  <rect class="fill b-{band}" x={L} y={Y} width={Math.max(0, x($fill) - L)} height={H} rx="3" />
  {#if b}
    {#each thresholds(b) as [t, k]}
      {#if t > 0 && t < 1}
        <line class="thr {k}" x1={x(t)} x2={x(t)} y1={Y - 3} y2={Y + H + 3} />
        <text class="tick" x={x(t)} y={Y + H + 13} text-anchor={b.noWarn || b.bad - b.warn >= 0.12 ? 'middle' : k === 'bad' ? 'start' : 'end'}>{`${k} ${fmtValue(t, 'ratio')}`}</text>
      {/if}
    {/each}
  {/if}
  <text class="val" x={Math.min(Math.max(x($fill), L + 24), R - 24)} y={Y + H + 30} text-anchor="middle">{fmtValue(v, 'ratio')}</text>
  <text class="lbl strong" x={L} y={Y + H + 46}>{bindings.part}</text>
  <text class="lbl" x={R} y={Y + H + 46} text-anchor="end">of {bindings.whole}</text>
</svg>
