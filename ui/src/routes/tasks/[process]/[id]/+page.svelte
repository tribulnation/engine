<!-- One task. The task is in the path; `?tab=` and `?q=` hold its tab and the filter of its log. -->
<script lang="ts">
  import { onDestroy } from 'svelte'
  import { page } from '$app/stores'
  import TaskPage from '$lib/pages/task/TaskPage.svelte'
  import { openTask } from '$lib/stores'

  $: key = `${$page.params.process}/${$page.params.id}`
  $: openTask(key)

  onDestroy(() => openTask(null))
</script>

<svelte:head><title>{key} · Engine</title></svelte:head>

<TaskPage {key} />
