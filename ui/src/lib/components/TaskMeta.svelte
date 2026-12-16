<script lang="ts">
  // The selected task's start, attempt, timing and params.
  import { createEventDispatcher, onMount } from 'svelte'
  import { task } from '$lib/stores'
  import { STOP_REASON_LABEL } from '$lib/status'
  import { fmtTime, uptime, dur, fmtParams } from '$lib/utils'

  const dispatch = createEventDispatcher<{ modify: null }>()

  // Tick every second so the uptime stays live.
  let tick = 0
  onMount(() => {
    const timer = setInterval(() => { tick++ }, 1000)
    return () => clearInterval(timer)
  })

  $: uptimeStr = tick >= 0 && $task?.status === 'running' ? uptime($task.started_at) : null
</script>

{#if $task}
  <div class="meta">
    <div class="meta-item">
      <div class="label">Start</div>
      <div class="meta-val mono" title="Explicit starts of this task, across engine restarts">#{$task.start}</div>
    </div>
    <div class="meta-item">
      <div class="label">Attempt</div>
      <div class="meta-val mono" class:warn={$task.attempt > 1} title="Attempts within this start">#{$task.attempt}</div>
    </div>
    <div class="meta-item">
      <div class="label">Started</div>
      <div class="meta-val mono">{fmtTime($task.started_at)}</div>
    </div>
    {#if uptimeStr}
      <div class="meta-item">
        <div class="label">Uptime</div>
        <div class="meta-val mono">{uptimeStr}</div>
      </div>
    {/if}
    {#if $task.stopped_at}
      <div class="meta-item">
        <div class="label">Stopped</div>
        <div class="meta-val mono">{fmtTime($task.stopped_at)} <span class="muted">({dur($task.started_at, $task.stopped_at)})</span></div>
      </div>
    {/if}
    {#if $task.stop_reason}
      <div class="meta-item">
        <div class="label">Stop reason</div>
        <div class="meta-val">{STOP_REASON_LABEL[$task.stop_reason]}</div>
      </div>
    {/if}
    <div class="meta-item params">
      <div class="label">Params</div>
      <button class="meta-val mono params-val" title="Modify params" on:click={() => dispatch('modify')}>{fmtParams($task.params)}</button>
    </div>
  </div>
{/if}

<style>
  .meta {
    padding: var(--s3) var(--pad-x); border-bottom: 1px solid var(--border);
    display: flex; flex-wrap: wrap; gap: var(--s3) var(--s6); flex-shrink: 0;
    background: var(--surface);
  }
  .meta-item { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
  .meta-val { font-size: var(--fs-md); color: var(--text); }
  .meta-val.mono { font-size: var(--fs-sm); }
  .meta-val.warn { color: var(--yellow); }
  .params { flex: 1; min-width: 160px; max-width: 520px; }
  .params-val {
    background: none; border: none; padding: 0; text-align: left; cursor: pointer;
    color: var(--text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .params-val:hover { color: var(--text); }

  @media (max-width: 720px) {
    .meta { gap: var(--s3) var(--s4); }
  }
</style>
