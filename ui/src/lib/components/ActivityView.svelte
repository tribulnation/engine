<!-- The Activity page: every control action seen on the live feed. -->
<script lang="ts">
  import { controlFeed, feedStatus } from '$lib/stores'
  import ActivityFeed from './ActivityFeed.svelte'
</script>

<div class="page">
  <div class="page-hdr">
    <span class="page-title">Activity</span>
    <span class="page-sub">Who started, stopped and restarted what, since this page opened</span>
  </div>
  {#if $feedStatus === 'polling'}
    <div class="alert warn note">The live feed is unavailable, so new actions won't show up until it reconnects.</div>
  {/if}
  <ActivityFeed
    actions={$controlFeed}
    empty="Actions from the UI, the CLI, the API and other tasks appear here as they happen. Past ones are in each task's logs."
  />
</div>

<style>
  .page { display: flex; flex-direction: column; }
  .note { margin-bottom: var(--s3); }
</style>
