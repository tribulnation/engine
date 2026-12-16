<!--
  JSON editor for a value no form covers: a free dict (`dict[str, Any]`), or with `list` a
  list of plain values. Fires `change` with the parsed value, or null when cleared;
  `incomplete` is true while the text isn't JSON of the right shape yet.
-->
<script lang="ts">
  import { createEventDispatcher } from 'svelte'
  import { isRecord } from '$lib/utils'

  export let value: unknown = undefined
  export let id: string
  export let invalid = false
  /** A list rather than a dict */
  export let list = false
  export let placeholder = ''
  /** Out: the text isn't JSON of the right shape */
  export let incomplete = false

  const dispatch = createEventDispatcher<{ change: unknown }>()

  /** The text typed; until then, the value's JSON. */
  let draft: string | undefined = undefined
  let problem = ''

  $: text = draft ?? (value == null || value === '' ? '' : JSON.stringify(value, null, 2))
  $: incomplete = !!problem
  $: rows = Math.min(10, Math.max(2, text.split('\n').length))

  function onInput(raw: string) {
    draft = raw
    if (!raw.trim()) {
      problem = ''
      value = null
      dispatch('change', null)
      return
    }
    let parsed: unknown
    try {
      parsed = JSON.parse(raw)
    } catch {
      problem = 'Not valid JSON yet.'
      return
    }
    if (list ? !Array.isArray(parsed) : !isRecord(parsed)) {
      problem = list ? 'Expected a JSON list: [...]' : 'Expected a JSON object: {...}'
      return
    }
    problem = ''
    value = parsed
    dispatch('change', parsed)
  }
</script>

<textarea
  {id}
  class="fi mono ji"
  class:invalid={invalid || !!problem}
  {rows}
  spellcheck="false"
  placeholder={placeholder || (list ? '[]' : '{}')}
  value={text}
  on:input={e => onInput(e.currentTarget.value)}
></textarea>
{#if problem}<div class="fhelp ji-problem">{problem}</div>{/if}

<style>
  .ji { height: auto; min-height: 0; padding-top: 6px; padding-bottom: 6px; resize: vertical; line-height: 1.4; }
  .ji-problem { color: var(--text-3); }
</style>
