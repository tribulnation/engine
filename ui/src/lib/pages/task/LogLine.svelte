<!-- One line of a task's log: when, how bad (said only when it is not plain info), what. A long line wraps; a
     traceback, and the lines after the first of a long message, wait behind a disclosure. A search marks its hits.
     A line that just arrived is tinted for a moment. The line is drawn once: it is given the same entry until it
     leaves the log. -->
<svelte:options immutable />

<script lang="ts">
  import { foldMessage, markHits } from '$lib/logs'
  import type { LogEntry } from '$lib/types'
  import { fmtLogTs, fmtTime } from '$lib/utils'

  export let e: LogEntry
  /** The search text, whose hits are marked */
  export let q = ''

  const SHORT: Record<string, string> = { WARNING: 'WARN', CRITICAL: 'CRIT', INFO: '' }
  // Live lines have no row id yet; one that is seconds old came in while the reader watched.
  const fresh = e.id === 0 && Date.now() - Date.parse(e.ts) < 3000

  $: f = foldMessage(e.msg)
  $: needle = q.trim()
  $: level = e.level.toUpperCase()
</script>

<div class="line {level.toLowerCase()}" class:fresh>
  <time class="ts" datetime={e.ts} title="{fmtTime(e.ts)} · {e.logger}">{fmtLogTs(e.ts)}</time>
  <span class="lv">{SHORT[level] ?? level}</span>
  <div class="msg">
    {#if f.more}
      <details>
        <summary>
          <span class="text">{#each markHits(f.text, needle) as part}{#if part.hit}<mark>{part.text}</mark>{:else}{part.text}{/if}{/each}</span>
          <span class="more"><svg class="caret" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"><path d="M3.5 1.5l3.5 3.5-3.5 3.5" /></svg><span class="sr-only">{f.label}</span></span>
        </summary>
        <pre>{#each markHits(f.more, needle) as part}{#if part.hit}<mark>{part.text}</mark>{:else}{part.text}{/if}{/each}</pre>
      </details>
    {:else}
      <span class="text">{#each markHits(f.text, needle) as part}{#if part.hit}<mark>{part.text}</mark>{:else}{part.text}{/if}{/each}</span>
    {/if}
  </div>
</div>

<style>
  .line {
    display: grid; grid-template-columns: 62px 40px minmax(0, 1fr); column-gap: 12px; align-items: baseline;
    padding: 5px 8px; border-bottom: 1px solid var(--border-soft);
    font-family: var(--font-data); font-size: 12.5px; line-height: 19px;
  }
  .ts { color: var(--muted-2); font-variant-numeric: tabular-nums; }
  .lv { font-size: 10.5px; font-weight: 700; letter-spacing: 0.04em; color: var(--muted-2); }
  .msg { min-width: 0; color: var(--text-soft); }
  .text { white-space: pre-wrap; overflow-wrap: anywhere; }
  .warning .lv, .warning .msg { color: var(--yellow-text); }
  .error .lv, .critical .lv, .error .msg, .critical .msg { color: var(--red-text); }
  .debug .msg { color: var(--muted); }
  mark { background: var(--accent-soft); color: var(--text); border-radius: 1px; }
  summary { cursor: pointer; list-style: none; }
  summary::-webkit-details-marker { display: none; }
  .more { display: inline-flex; align-items: center; justify-content: center; width: 28px; height: 19px; vertical-align: top; color: var(--muted); }
  summary:hover .more { color: var(--text); }
  .caret { fill: none; stroke: currentColor; stroke-width: 1.5; stroke-linecap: round; stroke-linejoin: round; transition: transform var(--t-fast); }
  details[open] .caret { transform: rotate(90deg); }
  pre { margin: 6px 0 4px; font: inherit; font-size: 12px; line-height: 18px; color: var(--muted); white-space: pre-wrap; overflow-wrap: anywhere; }

  .fresh { animation: fresh var(--t-flash) var(--ease-out) 1; }
  /* Neutral: the accent is of the errors' colour family, and a plain line is no failure. */
  @keyframes fresh { from { background: color-mix(in srgb, var(--text) 9%, transparent); } to { background: transparent; } }
  @media (prefers-reduced-motion: reduce) {
    .fresh { animation: none; }
  }

  @media (max-width: 768px) {
    /* When and how bad on the left, one over the other; what on the right. */
    .line { grid-template-columns: 62px minmax(0, 1fr); grid-template-rows: auto 1fr; padding: 9px 4px; font-size: 13px; line-height: 20px; }
    .ts { grid-column: 1; grid-row: 1; }
    .lv { grid-column: 1; grid-row: 2; align-self: start; }
    .msg { grid-column: 2; grid-row: 1 / span 2; }
    /* The whole line of a folded message opens it, a thumb high. */
    summary { min-height: 40px; margin: -9px 0; padding: 9px 0; }
    pre { font-size: 12.5px; line-height: 19px; }
  }
</style>
