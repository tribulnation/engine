<!-- A state that is not normal, in two or three words: soft tint, coloured by meaning. Normal states use Dot. -->
<script lang="ts">
  import Icon from './Icon.svelte'
  import type { IconName } from './icons'
  import type { Tone } from '$lib/derive'

  /** `quiet` is a grey fill, `outline` a hairline box for a normal state that still wants a label */
  export let tone: Tone | 'outline' = 'quiet'
  export let icon: IconName | null = null
</script>

<span class="tag {tone}">{#if icon}<Icon name={icon} size={12} />{/if}<slot /></span>

<style>
  .tag {
    display: inline-flex; align-items: center; gap: 5px; height: 20px; padding: 0 7px; border-radius: 3px;
    white-space: nowrap; vertical-align: middle;
    font-size: 10.5px; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase;
    background: var(--surface-2); color: var(--muted);
  }
  .bad { background: var(--red-soft); color: var(--red-text); }
  .warn { background: var(--yellow-soft); color: var(--yellow-text); }
  .good { background: var(--green-soft); color: var(--green-text); }
  .info { background: var(--blue-soft); color: var(--blue-text); }
  .outline { background: none; border: 1px solid var(--border); color: var(--muted-2); }
  @media (max-width: 768px) {
    .tag { font-size: 11px; }
  }
</style>
