<!-- Test harness: an `ObjectList` whose bound `incomplete` is shown in `data-incomplete`. -->
<script lang="ts">
  import ObjectList from '$lib/components/ObjectList.svelte'
  import type { FormField } from '$lib/types'

  export let fields: FormField[]
  export let value: unknown

  let incomplete = false
</script>

<div data-incomplete={String(incomplete)}>
  <ObjectList id="hedges" {fields} {value} bind:incomplete />
</div>
