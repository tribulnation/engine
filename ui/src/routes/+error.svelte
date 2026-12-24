<!-- A URL that is no page of the dashboard, or a page that failed to open. -->
<script lang="ts">
  import { page } from '$app/stores'
  import ErrorState from '$lib/ui/ErrorState.svelte'
  import Head from '$lib/ui/Head.svelte'
  import { PAGES } from '$lib/routes'

  $: missing = $page.status === 404
</script>

<svelte:head><title>{missing ? 'Page not found' : 'Error'} · Engine</title></svelte:head>

<!-- As a task or a stack that is not there: the name asked for, one line, one way on. -->
{#if missing}
  <Head bare>
    {$page.url.pathname}
    <svelte:fragment slot="meta">No such page.</svelte:fragment>
    <svelte:fragment slot="actions"><a class="btn" href={PAGES.tasks}>All tasks</a></svelte:fragment>
  </Head>
{:else}
  <Head bare>{$page.url.pathname}</Head>
  <div class="gap"><ErrorState title="The page could not be shown" message={$page.error?.message ?? ''} on:retry={() => location.reload()} /></div>
{/if}

<style>
  .gap { margin-top: 24px; }
</style>
