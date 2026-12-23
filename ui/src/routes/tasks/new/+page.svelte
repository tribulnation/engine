<!-- Start a task: `?process=<name>` opens that process's params; without it, pick the process first. -->
<script lang="ts">
  import { page } from '$app/stores'
  import ProcessPick from '$lib/form/ProcessPick.svelte'
  import TaskForm from '$lib/form/TaskForm.svelte'

  $: process = $page.url.searchParams.get('process') ?? ''
</script>

<svelte:head><title>{process ? `Start ${process}` : 'Start a task'} · Engine</title></svelte:head>

{#if process}
  {#key process}<TaskForm {process} />{/key}
{:else}
  <ProcessPick />
{/if}
