<script lang="ts">
  // Starts and their attempts, newest first: picks which logs the panel beside it shows.
  import { attempts, logScope, task } from '$lib/stores'
  import { ALL_LOGS, groupByStart, outcome, sameScope } from '$lib/logs'
  import type { LogScope } from '$lib/logs'
  import { fmtTime } from '$lib/utils'

  $: groups = groupByStart($attempts)

  function pick(scope: LogScope) {
    logScope.set(scope)
  }
</script>

<nav class="rail" aria-label="Logs by start and attempt">
  <button class="r-item r-all" class:on={sameScope($logScope, ALL_LOGS)} aria-pressed={sameScope($logScope, ALL_LOGS)} on:click={() => pick(ALL_LOGS)}>
    All logs
  </button>
  {#each groups as g (g.start)}
    {@const whole = { start: g.start, attempt: null }}
    <div class="r-group">
      <button class="r-item r-start" class:on={sameScope($logScope, whole)} aria-pressed={sameScope($logScope, whole)} on:click={() => pick(whole)} title="Every log line of start {g.start}">
        <span class="label">Start {g.start}</span>
        {#if $task?.start === g.start}<span class="chip c-blue">current</span>{/if}
        <span class="spacer"></span>
        <span class="r-time mono">{fmtTime(g.started_at)}</span>
      </button>
      {#each g.attempts as a (a.attempt)}
        {@const scope = { start: a.start, attempt: a.attempt }}
        {@const o = outcome(a, $task)}
        <button class="r-item r-att" class:on={sameScope($logScope, scope)} aria-pressed={sameScope($logScope, scope)} on:click={() => pick(scope)}>
          <span class="r-line">
            <span class="dot st-{o.status}"></span>
            <span class="r-num mono">#{a.attempt}</span>
            <span class="r-st st-{o.status}">{o.label}</span>
            <span class="spacer"></span>
            <span class="count" title="{a.log_count} log lines">{a.log_count}</span>
          </span>
          {#if a.error}
            <span class="r-err mono" title={a.error}>{a.error}</span>
          {/if}
        </button>
      {/each}
    </div>
  {/each}
  {#if groups.length === 0}
    <div class="r-none">No attempts recorded yet.</div>
  {/if}
</nav>

<style>
  .rail {
    width: 232px; flex-shrink: 0; overflow-y: auto;
    border-right: 1px solid var(--border); background: var(--surface);
    padding: var(--s2) var(--s2) var(--s4);
    display: flex; flex-direction: column; gap: var(--s1);
  }
  .r-item {
    display: flex; flex-direction: column; align-items: stretch; gap: 2px; width: 100%;
    padding: 5px var(--s2); border: 1px solid transparent; border-radius: var(--r-sm);
    background: none; color: var(--text-2); cursor: pointer; text-align: left;
    font-size: var(--fs-sm);
  }
  .r-item:hover { background: var(--surface-2); color: var(--text); }
  .r-item.on { background: var(--surface-2); border-color: var(--border-strong); color: var(--text); }
  .r-item.on.r-att, .r-item.on.r-all { box-shadow: inset 2px 0 0 var(--accent-line); }
  .r-all { font-weight: 600; }
  .r-group { display: flex; flex-direction: column; gap: 1px; margin-top: var(--s2); }
  .r-start { flex-direction: row; align-items: center; gap: 6px; }
  .r-start.on { box-shadow: inset 2px 0 0 var(--accent-line); }
  .r-time { font-size: var(--fs-label); color: var(--text-3); }
  .r-att { padding-left: var(--s4); }
  .r-line { display: flex; align-items: center; gap: 6px; min-width: 0; }
  .r-num { font-weight: 600; color: var(--text); }
  .r-st { color: var(--st); font-size: var(--fs-label); font-weight: 600; text-transform: uppercase; letter-spacing: .4px; }
  .r-st.st-stopped { color: var(--text-3); }
  .r-err {
    font-size: var(--fs-label); color: var(--red); padding-left: 14px;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .r-none { font-size: var(--fs-sm); color: var(--text-3); padding: var(--s2); }

  @media (max-width: 720px) {
    .rail { display: none; }
  }
</style>
