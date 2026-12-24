<!-- The name of a task, stack or process: mono, never cut (it wraps), and a link to its page. A task's process part is muted. -->
<script lang="ts">
  import { processHref, stackHref, taskHref } from '$lib/routes'

  export let kind: 'task' | 'stack' | 'process'
  /** A task's key (`process/id`), a stack's name or a process's name */
  export let name: string
  /** Leave the link out where the name is already inside one, or is the page's own title */
  export let link = true

  $: href = kind === 'task' ? taskHref(name) : kind === 'stack' ? stackHref(name) : processHref(name)
  $: cut = kind === 'task' ? name.indexOf('/') + 1 : 0
</script>

<svelte:element this={link ? 'a' : 'span'} class="ename" href={link ? href : undefined}>{#if cut}<span class="p">{name.slice(0, cut)}</span>{/if}{name.slice(cut)}</svelte:element>

<style>
  .ename { font-family: var(--font-data); font-size: 13px; font-weight: 600; overflow-wrap: anywhere; line-height: 1.35; }
  .p { color: var(--muted-2); font-weight: 500; }
  a.ename:hover { color: var(--accent-text); }
</style>
