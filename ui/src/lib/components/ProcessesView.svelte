<script lang="ts">
  import { processes, openModal, liveTasks, loaded, selectTask } from '$lib/stores'
  import { formFields, fieldLabel, fmtDefault, fmtRestart, fmtRequirement } from '$lib/utils'
  import Markdown from '$lib/components/Markdown.svelte'
  import type { Process, RestartPolicy } from '$lib/types'

  function policyColor(r: RestartPolicy): string {
    return r.on === 'always' ? 'c-green' : r.on === 'error' ? 'c-yellow' : ''
  }

  function scrollTo(name: string) {
    document.getElementById(`proc-${name}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  /** Live tasks of a process. */
  function tasksOf(p: Process, live: typeof $liveTasks) {
    return live.filter(t => t.process === p.name)
  }
</script>

<div class="page">
  <div class="page-hdr">
    <span class="page-title">Processes</span>
    {#if $loaded}<span class="page-sub">{$processes.length} registered</span>{/if}
  </div>

  {#if !$loaded}
    <div class="empty"><div class="empty-title">Loading processes…</div></div>
  {:else if $processes.length === 0}
    <div class="empty">
      <div class="empty-title">No processes registered</div>
      <div class="empty-hint">List them under <span class="mono">processes</span> in engine.toml, or run <span class="mono">engine register module:Class</span>.</div>
    </div>
  {:else}
    <div class="grid">
      {#each $processes as proc (proc.name)}
        {@const fields = formFields(proc)}
        {@const running = tasksOf(proc, $liveTasks)}
        <article class="card" id="proc-{proc.name}">
          <header class="card-top">
            <div class="name-row">
              <h3 class="name mono">{proc.name}</h3>
              <button class="btn small primary" on:click={() => openModal(proc.name)}>Start…</button>
            </div>
            <div class="origin mono">{proc.module}.{proc.class_name}</div>
            {#if proc.description}
              <div class="desc"><Markdown content={proc.description} /></div>
            {/if}
          </header>

          <section class="sec">
            <div class="label">Params</div>
            {#if fields.length === 0}
              <div class="none">None</div>
            {:else}
              <table class="params">
                <tbody>
                  {#each fields as f (f.key)}
                    <tr>
                      <td class="p-name mono">{f.key}{#if f.required}<span class="req" title="required">*</span>{/if}</td>
                      <td><span class="chip t-{f.item ?? f.type}">{fieldLabel(f)}</span></td>
                      <td class="p-default mono">{#if !f.required}= {fmtDefault(f.default)}{/if}</td>
                    </tr>
                  {/each}
                </tbody>
              </table>
            {/if}
          </section>

          {#if proc.requirements.length}
            <section class="sec">
              <div class="label">Requires</div>
              <div class="chips">
                {#each proc.requirements as r (r.name)}
                  <button class="chip c-purple" title="Attribute {r.name} requires a {r.process} task" on:click={() => scrollTo(r.process)}>
                    {fmtRequirement(r)}
                  </button>
                {/each}
              </div>
            </section>
          {/if}

          {#if proc.states.length || proc.streams.length || proc.rpcs.length}
            <section class="sec members">
              {#if proc.states.length}
                <div class="member">
                  <div class="label">States</div>
                  <div class="chips">{#each proc.states as s (s.name)}<span class="chip" class:c-blue={s.ui} class:derived={s.derived} title={(s.derived ? 'Derived from other States. ' : '') + (s.ui ? 'Shown live on its tasks' : 'Hidden from the dashboard (ui=False)')}>{s.name}</span>{/each}</div>
                </div>
              {/if}
              {#if proc.streams.length}
                <div class="member">
                  <div class="label">Streams</div>
                  <div class="chips">{#each proc.streams as s (s)}<span class="chip c-cyan">{s}</span>{/each}</div>
                </div>
              {/if}
              {#if proc.rpcs.length}
                <div class="member">
                  <div class="label">RPCs</div>
                  <div class="chips">{#each proc.rpcs as s (s)}<span class="chip c-yellow">{s}()</span>{/each}</div>
                </div>
              {/if}
            </section>
          {/if}

          <footer class="card-foot">
            <span class="chip {policyColor(proc.restart)}" title="Restart policy">↻ {fmtRestart(proc.restart)}</span>
            {#if running.length}
              <span class="live">
                {#each running as t (t.key)}
                  <button class="chip" on:click={() => selectTask(t.key)} title="{t.key}: {t.status}">
                    <span class="dot st-{t.status}"></span>{t.id}
                  </button>
                {/each}
              </span>
            {/if}
          </footer>
        </article>
      {/each}
    </div>
  {/if}
</div>

<style>
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 380px), 1fr)); gap: var(--s4); align-items: start; }
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: var(--r);
    display: flex; flex-direction: column; min-width: 0; scroll-margin-top: var(--s4);
  }
  .card:hover { border-color: var(--border-strong); }
  .card-top { padding: var(--s4) var(--s4) var(--s3); border-bottom: 1px solid var(--border); }
  .name-row { display: flex; align-items: center; justify-content: space-between; gap: var(--s2); }
  .name { font-size: 14px; font-weight: 600; overflow-wrap: anywhere; }
  .origin { font-size: var(--fs-label); color: var(--text-3); margin-top: 2px; overflow-wrap: anywhere; }
  .desc { font-size: var(--fs-sm); color: var(--text-2); margin-top: var(--s2); line-height: 1.55; }

  .sec { padding: var(--s3) var(--s4); border-bottom: 1px solid var(--border); display: flex; flex-direction: column; gap: 6px; }
  .none { font-size: var(--fs-sm); color: var(--text-3); }
  .params { width: 100%; border-collapse: collapse; }
  .params td { padding: 3px var(--s2) 3px 0; vertical-align: middle; }
  .p-name { font-size: var(--fs-sm); color: var(--text); overflow-wrap: anywhere; }
  .req { color: var(--red); margin-left: 2px; }
  .p-default { font-size: var(--fs-label); color: var(--text-3); overflow-wrap: anywhere; }
  .chips { display: flex; flex-wrap: wrap; gap: var(--s1); }
  .chip.derived { font-style: italic; }
  .members { flex-direction: row; flex-wrap: wrap; gap: var(--s3) var(--s5); }
  .member { display: flex; flex-direction: column; gap: 6px; }

  .card-foot { padding: var(--s3) var(--s4); display: flex; align-items: center; gap: var(--s2); flex-wrap: wrap; margin-top: auto; }
  .card-foot > .chip { white-space: normal; }
  .live { display: flex; gap: var(--s1); flex-wrap: wrap; margin-left: auto; }
  .live .dot { width: 6px; height: 6px; }
</style>
