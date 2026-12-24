<!-- Edit a stack's declaration; `?task=<process/id>` goes to that task's column. -->
<script lang="ts">
  import { page } from '$app/stores'
  import StackForm from '$lib/form/StackForm.svelte'

  $: name = $page.params.name ?? ''
</script>

<svelte:head><title>Edit {name} · Engine</title></svelte:head>

{#key name}<StackForm {name} focus={$page.url.searchParams.get('task')} />{/key}
