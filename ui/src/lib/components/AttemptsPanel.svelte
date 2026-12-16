<script lang="ts">
  import { activeTab, attempts, logScope, task } from '$lib/stores'
  import { groupByStart, outcome } from '$lib/logs'
  import type { LogScope } from '$lib/logs'
  import { fmtTime, dur } from '$lib/utils'

  /** Attempts whose traceback is expanded, as `start.attempt`. */
  let open = new Set<string>()

  function toggle(id: string) {
    if (open.has(id)) open.delete(id)
    else open.add(id)
    open = open
  }

  /** Show the logs of a start or one of its attempts. */
  function showLogs(scope: LogScope) {
    logScope.set(scope)
    activeTab.set('logs')
  }

  $: groups = groupByStart($attempts)
</script>

<div class="att-body">
  {#if groups.length === 0}
    <div class="empty">
      <div class="empty-title">No attempts recorded</div>
      <div class="empty-hint">Each run of the task, including automatic restarts, is listed here with its error, grouped by the start it belongs to.</div>
    </div>
  {:else}
    <div class="scroll-x">
      <table class="table">
        <thead>
          <tr>
            <th>Attempt</th>
            <th>Started</th>
            <th>Duration</th>
            <th>Result</th>
            <th class="logs-col">Logs</th>
          </tr>
        </thead>
        {#each groups as g (g.start)}
          <tbody>
            <tr class="grp">
              <td colspan="5">
                <div class="grp-row">
                  <span class="label grp-title">Start {g.start}</span>
                  {#if $task?.start === g.start}<span class="chip c-blue">current</span>{/if}
                  <span class="muted grp-meta">{g.attempts.length} attempt{g.attempts.length === 1 ? '' : 's'} · {fmtTime(g.started_at)}</span>
                  <span class="spacer"></span>
                  <button class="btn small ghost" on:click={() => showLogs({ start: g.start, attempt: null })}>All logs of start {g.start} →</button>
                </div>
              </td>
            </tr>
            {#each g.attempts as a (a.attempt)}
              {@const id = `${a.start}.${a.attempt}`}
              {@const o = outcome(a, $task)}
              <tr>
                <td class="mono num">#{a.attempt}</td>
                <td class="mono muted">{fmtTime(a.started_at)}</td>
                <td class="mono">{a.ended_at ? dur(a.started_at, a.ended_at) : '…'}</td>
                <td><div class="result">
                  {#if a.error}
                    <span class="err mono">{a.error}</span>
                    {#if a.traceback}
                      <button class="btn small tb-btn" aria-expanded={open.has(id)} on:click={() => toggle(id)}>
                        {open.has(id) ? 'Hide traceback' : 'Traceback'}
                      </button>
                    {/if}
                  {:else}
                    <span class="badge st-{o.status}"><span class="dot st-{o.status}"></span>{o.label}</span>
                  {/if}
                </div></td>
                <td class="logs-col">
                  <button class="btn small" title="Show the logs of this attempt" on:click={() => showLogs({ start: a.start, attempt: a.attempt })}>
                    {a.log_count} →
                  </button>
                </td>
              </tr>
              {#if a.traceback && open.has(id)}
                <tr class="tb-row">
                  <td colspan="5"><pre class="pre">{a.traceback.trim()}</pre></td>
                </tr>
              {/if}
            {/each}
          </tbody>
        {/each}
      </table>
    </div>
  {/if}
</div>

<style>
  .att-body { flex: 1; overflow-y: auto; padding: var(--s2) var(--pad-x) var(--s5); display: flex; flex-direction: column; }
  .scroll-x { overflow-x: auto; }
  .num { color: var(--text-2); font-weight: 600; }
  .grp td { padding-top: var(--s4); background: none; }
  .grp-row { display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; }
  .grp-title { color: var(--text); }
  .grp-meta { font-size: var(--fs-sm); }
  .result { display: flex; align-items: flex-start; gap: var(--s2); flex-wrap: wrap; }
  .err { color: var(--red); white-space: pre-wrap; word-break: break-word; }
  .tb-btn { flex-shrink: 0; }
  .logs-col { text-align: right; padding-right: 0; }
  .tb-row td { padding-top: 0; }
  .tb-row .pre { max-height: 320px; }
</style>
