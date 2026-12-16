<!-- level: a band bar (ok, warn, bad) with a needle at the value. -->
<script lang="ts">
  import { fmtValue, resolvedBands, thresholds } from '$lib/metricsData'
  import type { DiagramInput } from '$lib/metricsData'
  import { glide } from './motion'

  export let input: DiagramInput

  const W = 320, L = 20, R = 300, Y = 64, H = 12
  $: ({ value: v, decl } = input)
  $: b = resolvedBands(decl.bands)
  $: hi = b ? Math.max(b.warn, b.bad) * (b.worse === 'higher' ? 1.3 : 1.8) : 0
  $: max = Math.max(hi, Math.abs(v) * 1.2, decl.unit === 'ratio' || decl.unit === 'bool' ? 0 : 1e-9) || 1
  $: x = (t: number) => L + Math.max(0, Math.min(1, t / max)) * (R - L)
  $: zones = !b ? [] : b.worse === 'higher'
    ? [{ c: 'ok', a: 0, z: b.warn }, { c: 'warn', a: b.warn, z: b.bad }, { c: 'bad', a: b.bad, z: max }]
    : [{ c: 'bad', a: 0, z: b.bad }, { c: 'warn', a: b.bad, z: b.warn }, { c: 'ok', a: b.warn, z: max }]
  const pos = glide(0)
  $: pos.set(v)
  $: xn = x($pos)
</script>

<svg viewBox="0 0 {W} 120" role="img" aria-label="Level {fmtValue(v, decl.unit)}">
  {#if zones.length}
    {#each zones as z}
      {#if z.z > z.a}<rect class="zone {z.c}" x={x(z.a)} y={Y} width={x(z.z) - x(z.a)} height={H} />{/if}
    {/each}
    {#each b ? thresholds(b).map(([t]) => t) : [] as t}
      {#if t !== undefined}<text class="tick" x={x(t)} y={Y + H + 16} text-anchor="middle">{fmtValue(t, decl.unit)}</text>{/if}
    {/each}
  {:else}
    <rect class="track" x={L} y={Y} width={R - L} height={H} rx="3" />
    <rect class="fill b-none" x={L} y={Y} width={Math.max(0, xn - L)} height={H} rx="3" />
  {/if}
  <text class="tick" x={L} y={Y + H + 16}>0</text>
  <path class="needle" d="M{xn} {Y + H + 2}L{xn - 6} {Y - 10}h12z" />
  <text class="val" x={Math.min(Math.max(xn, L + 30), R - 30)} y={Y - 18} text-anchor="middle">{fmtValue(v, decl.unit)}</text>
</svg>
