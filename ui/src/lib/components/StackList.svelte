<!-- The stacks: the ones that need a look first, each with why in a few words; the rest quiet. -->
<script lang="ts">
  import { stacks, stacksLoaded, selectedStack, selectStack, stackWrite } from '$lib/stores'
  import { alarm, filterStacks, rowNote, sortStacks, statusTone, statusWord } from '$lib/stacks'

  let query = ''

  $: shown = filterStacks(sortStacks($stacks), query)
  $: look = shown.filter(alarm)
  $: rest = shown.filter(s => !alarm(s))
  /** The quiet section's title: a quiet pause isn't as declared, so it says so */
  $: restLabel = rest.some(s => s.status === 'paused') ? 'As declared or paused' : look.length ? 'As declared' : 'All as declared'
</script>

<aside class="sidebar stack-list">
  {#if $stacks.length > 6 || query}
    <div class="search">
      <svg class="search-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
      <input class="fi search-input" type="search" placeholder="Search stacks, tasks, owners" aria-label="Search stacks" bind:value={query} />
    </div>
  {/if}

  <div class="body">
    {#if !$stacksLoaded}
      <div class="skeleton" aria-label="Loading stacks">
        {#each [0, 1, 2, 3] as i (i)}<div class="sk-row"><span class="sk-dot"></span><span class="sk-bar" style="width: {60 + (i % 3) * 12}%"></span></div>{/each}
      </div>
    {:else if $stacks.length === 0}
      <div class="first-use">
        <div class="empty-title">No stacks yet</div>
        <div class="empty-hint">A stack is a named group of tasks the engine keeps as declared: it restores them, and every change goes through a plan you confirm.</div>
      </div>
    {:else if shown.length === 0}
      <div class="sidebar-note">
        Nothing matches “{query}”. <button class="link" on:click={() => { query = '' }}>Clear search</button>
      </div>
    {:else}
      {#if look.length}
        <div class="sec">
          <span class="label look">Needs a look</span>
          <span class="count bad">{look.length}</span>
        </div>
        {#each look as s (s.spec.name)}
          <button class="row" class:selected={$selectedStack === s.spec.name} on:click={() => selectStack(s.spec.name)} title={statusWord(s.status)}>
            <span class="dot {statusTone(s)}"></span>
            <span class="row-body">
              <span class="row-name mono">{s.spec.name}</span>
              <span class="row-sub st-text {statusTone(s)}">{rowNote(s)}</span>
            </span>
          </button>
        {/each}
      {/if}
      {#if rest.length}
        <div class="sec">
          <span class="label">{restLabel}</span>
          <span class="count">{rest.length}</span>
        </div>
        {#each rest as s (s.spec.name)}
          <button class="row" class:selected={$selectedStack === s.spec.name} on:click={() => selectStack(s.spec.name)} title={statusWord(s.status)}>
            <span class="dot {statusTone(s)}"></span>
            <span class="row-body">
              <span class="row-name mono">{s.spec.name}</span>
              <span class="row-sub">{rowNote(s)}</span>
            </span>
          </button>
        {/each}
      {/if}
    {/if}
  </div>

  <div class="foot">
    <button class="btn new" on:click={() => stackWrite.set({ mode: 'create', name: null })}>
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>
      New stack
    </button>
  </div>
</aside>

<style>
  .sidebar {
    width: 300px; flex-shrink: 0;
    background: var(--surface); border-right: 1px solid var(--border);
    display: flex; flex-direction: column; min-height: 0;
  }
  .search { position: relative; padding: var(--s3); border-bottom: 1px solid var(--border); }
  .search-icon { position: absolute; left: calc(var(--s3) + 10px); top: 50%; transform: translateY(-50%); color: var(--text-3); pointer-events: none; }
  .search-input { padding-left: 30px; height: 32px; }
  .body { flex: 1; overflow-y: auto; padding-bottom: var(--s2); }
  .sec { display: flex; align-items: center; justify-content: space-between; padding: var(--s4) var(--s3) var(--s1); }
  .label.look { color: var(--text-2); }
  .sidebar-note { padding: var(--s3); color: var(--text-3); font-size: var(--fs-sm); }
  .first-use { padding: var(--s5) var(--s4); display: flex; flex-direction: column; gap: var(--s2); }

  .row {
    width: 100%; min-height: 44px; display: flex; align-items: flex-start; gap: var(--s2);
    padding: 7px var(--s3); text-align: left;
    background: transparent; border: none; border-left: 2px solid transparent;
    color: var(--text); cursor: pointer;
  }
  .row:hover { background: var(--surface-2); }
  .row.selected { background: var(--accent-dim); border-left-color: var(--accent-line); }
  .row .dot { margin-top: 6px; animation: none; }
  .row-body { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  .row-name { font-size: var(--fs-md); font-weight: 500; overflow-wrap: anywhere; }
  .row-sub { font-size: var(--fs-sm); color: var(--text-3); overflow-wrap: anywhere; }

  .skeleton { padding: var(--s4) var(--s3); display: flex; flex-direction: column; gap: var(--s4); }
  .sk-row { display: flex; align-items: center; gap: var(--s2); }
  .sk-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--surface-3); }
  .sk-bar { height: 10px; border-radius: 4px; background: var(--surface-2); }

  .foot { border-top: 1px solid var(--border); padding: var(--s3); }
  .new { width: 100%; height: 34px; }

  @media (max-width: 720px) {
    .sidebar { width: 100%; flex: 1; border-right: none; }
    .search-input { font-size: 16px; height: 40px; }
    .row { padding: 10px var(--s4); }
    .sec { padding-left: var(--s4); padding-right: var(--s4); }
    .new { height: 40px; }
  }
</style>
