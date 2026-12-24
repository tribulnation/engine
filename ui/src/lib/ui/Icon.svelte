<!-- A Phosphor bold glyph by name (see icons.ts). Decorative: the control around it carries the name. -->
<script lang="ts">
  import { ICONS } from './icons'
  import type { IconName } from './icons'

  export let name: IconName
  /** Square size in px */
  export let size = 16
</script>

<svg class="icon" width={size} height={size} viewBox="0 0 256 256" fill="currentColor" aria-hidden="true"><path d={ICONS[name]} /></svg>

<style>
  .icon { flex: none; display: block; }
</style>
