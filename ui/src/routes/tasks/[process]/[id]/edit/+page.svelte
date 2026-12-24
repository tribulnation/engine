<!-- Edit the params of one task; applying restarts it. -->
<script lang="ts">
  import { page } from '$app/stores'
  import TaskForm from '$lib/form/TaskForm.svelte'

  $: process = $page.params.process ?? ''
  $: id = $page.params.id ?? ''
</script>

<svelte:head><title>Edit {process}/{id} · Engine</title></svelte:head>

{#key `${process}/${id}`}<TaskForm {process} {id} />{/key}
