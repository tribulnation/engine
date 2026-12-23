<!-- One process: its name, its one line and Start task; then its tasks, what a task of it is started with (Params)
     and the rest of its declaration (About), as tabs (`?tab=`). -->
<script lang="ts">
  import { page } from '$app/stores'
  import Markdown from '$lib/components/Markdown.svelte'
  import { shortReason, taskMark, tries } from '$lib/derive'
  import { flagsOf, usesOf } from '$lib/graph'
  import { statusOf, tasks } from '$lib/live'
  import { defaultText, fmtRpc, handlerWhen, loopWhen, processMark, requiredBy, summary, tasksOf, typeText, unwrap } from '$lib/pages/processes/process'
  import { stopWord } from '$lib/pages/tasks/list'
  import { PAGES, newTaskHref, processHref, taskHref, withQuery } from '$lib/routes'
  import { loaded, processes, taskStack } from '$lib/stores'
  import Head from '$lib/ui/Head.svelte'
  import KeyValues from '$lib/ui/KeyValues.svelte'
  import List from '$lib/ui/List.svelte'
  import Mark from '$lib/ui/Mark.svelte'
  import RelTime from '$lib/ui/RelTime.svelte'
  import Skeleton from '$lib/ui/Skeleton.svelte'
  import Tabs from '$lib/ui/Tabs.svelte'
  import { queryParam } from '$lib/url'
  import { formFields, restartSentence } from '$lib/utils'

  const TABS = [{ id: 'tasks', label: 'Tasks' }, { id: 'params', label: 'Params' }, { id: 'about', label: 'About' }]
  const tab = queryParam('tab', 'tasks', ['tasks', 'params', 'about'])

  $: name = $page.params.name ?? ''
  $: proc = $processes.find(p => p.name === name) ?? null
  $: decl = proc?.declaration ?? null
  $: fields = formFields(proc)
  $: own = tasksOf($tasks, name)
  $: dependents = requiredBy($processes, name)
  $: doc = unwrap(decl?.doc ?? proc?.description ?? '')
  $: line = summary(doc).replace(/`/g, '')
  const cut = (key: string) => key.indexOf('/') + 1
</script>

<svelte:head><title>{name} · Processes · Engine</title></svelte:head>

{#if !$loaded}
  <Head>{name}</Head>
  <div class="gap"><Skeleton rows={4} label="Loading the process" /></div>
{:else if !proc || !decl}
  <Head bare>
    {name}
    <svelte:fragment slot="meta">No such process. It may have been renamed, or taken out of engine.toml.</svelte:fragment>
    <svelte:fragment slot="actions"><a class="btn" href={PAGES.processes}>All processes</a></svelte:fragment>
  </Head>
{:else}
  <Head mark={processMark($tasks, name)}>
    {name}
    <svelte:fragment slot="meta">{line}</svelte:fragment>
    <svelte:fragment slot="actions"><a class="btn wire" href={newTaskHref(name)}>Start task</a></svelte:fragment>
  </Head>

  <Tabs tabs={TABS} bind:value={$tab} label="Sections of {name}" />
  <div role="tabpanel" aria-labelledby="tab-{$tab}">
    {#if $tab === 'tasks'}
      {#if own.length === 0}
        <p class="none">No task of it has run here.</p>
      {:else}
        <List label="Tasks of {name}">
          {#each own as t (t.key)}
            {@const mark = taskMark(t, proc)}
            {@const again = tries(t, proc)}
            <li>
              <a class="row" class:off={t.status === 'stopped'} href={taskHref(t.key)}>
                <Mark {...mark} />
                <span class="name"><span class="p">{t.key.slice(0, cut(t.key))}</span>{t.key.slice(cut(t.key))}</span>
                {#if $taskStack[t.key]}<span class="of">{$taskStack[t.key]}</span>{/if}
                {#if t.status === 'error'}
                  <span class="when"><RelTime at={t.stopped_at} /></span>
                  <span class="why bad">{shortReason(t.error) || 'failed'}</span>
                {:else if t.status === 'stopped'}
                  <span class="when">{stopWord($statusOf(t).word)} <RelTime at={t.stopped_at} /></span>
                {:else if again || mark.kind !== 'run'}
                  <span class="when inline" class:warn={mark.kind === 'warn'}>{again ?? mark.label}</span>
                {/if}
              </a>
            </li>
          {/each}
        </List>
      {/if}
    {:else if $tab === 'params'}
      {#if fields.length === 0}
        <p class="none">It takes no params: a task needs only its id.</p>
      {:else}
        <KeyValues>
          {#each fields as f (f.key)}
            {@const d = defaultText(f)}
            <div>
              <dt>{f.key}</dt>
              <dd>
                <span class="takes">{typeText(f)}</span>
                <span class="dflt">{#if f.required}required{:else if d}{d.value}{#if d.unit}{' '}{d.unit}{/if}{:else}none{/if}</span>
                {#if f.description}<div class="doc"><Markdown content={f.description} /></div>{/if}
              </dd>
            </div>
          {/each}
        </KeyValues>
      {/if}
    {:else}
      {#if doc.replace(/`/g, '').trim() !== line.trim()}<div class="text"><Markdown content={doc} /></div>{/if}
      <KeyValues>
        <div><dt>restarts</dt><dd>{restartSentence(proc.restart)}</dd></div>
        <div><dt>class</dt><dd>{proc.module}.{proc.class_name}</dd></div>
        {#if decl.file}<div><dt>source</dt><dd>{decl.file}{decl.line ? `:${decl.line}` : ''}</dd></div>{/if}
        {#if decl.id}<div><dt>task id</dt><dd>{decl.id}</dd></div>{/if}
        {#if decl.colocation.length}
          <div><dt>one worker with</dt><dd>{#each decl.colocation as other, i (other)}{i ? ', ' : ''}<a href={processHref(other)}>{other}</a>{/each}</dd></div>
        {/if}
        {#each decl.requires as r (r.name)}
          <div>
            <dt>requires</dt>
            <dd>
              <a href={processHref(r.process)}>{r.process}</a> as {r.name}{r.all ? ', one task per id' : ''}{#each [...flagsOf(r), ...usesOf(decl, r)] as more (more)}<span class="sep">{' · '}</span>{more}{/each}
              <div class="doc">from {r.key}{#if r.doc}<Markdown content={unwrap(r.doc)} />{/if}</div>
            </dd>
          </div>
        {/each}
        {#if dependents.length}
          <div><dt>required by</dt><dd>{#each dependents as d, i (d.process + d.requirement.name)}{i ? ', ' : ''}<a href={processHref(d.process)}>{d.process}</a>{/each}</dd></div>
        {/if}
        {#each decl.states as s (s.name)}
          <div>
            <dt>{s.derived ? 'derived' : 'state'}</dt>
            <dd>{s.name} <span class="takes">{s.type}</span>{#if !s.ui}<span class="sep">{' · '}</span><span class="takes">not on the dashboard</span>{/if}{#if s.doc}<div class="doc"><Markdown content={unwrap(s.doc)} /></div>{/if}</dd>
          </div>
        {/each}
        {#each decl.streams as s (s.name)}
          <div><dt>stream</dt><dd>{s.name} <span class="takes">{s.type}</span>{#if s.doc}<div class="doc"><Markdown content={unwrap(s.doc)} /></div>{/if}</dd></div>
        {/each}
        {#if decl.setup}<div><dt>setup</dt><dd><div class="doc first"><Markdown content={unwrap(decl.setup)} /></div></dd></div>{/if}
        {#each decl.loops as l (l.name)}
          <div><dt>loop</dt><dd>{l.name}{#if loopWhen(l)}{' '}<span class="takes">{loopWhen(l)}</span>{/if}{#if l.doc}<div class="doc"><Markdown content={unwrap(l.doc)} /></div>{/if}</dd></div>
        {/each}
        {#each decl.handlers as h (h.name)}
          <div><dt>handler</dt><dd>{h.name} <span class="takes">{handlerWhen(h)}</span>{#if h.doc}<div class="doc"><Markdown content={unwrap(h.doc)} /></div>{/if}</dd></div>
        {/each}
        {#each decl.rpcs as r (r.name)}
          <div><dt>rpc</dt><dd>{fmtRpc(r)} <span class="takes">times out after {r.timeout} s</span>{#if r.doc}<div class="doc"><Markdown content={unwrap(r.doc)} /></div>{/if}</dd></div>
        {/each}
        {#if decl.shutdown}<div><dt>shutdown</dt><dd><div class="doc first"><Markdown content={unwrap(decl.shutdown)} /></div></dd></div>{/if}
      </KeyValues>
      {#if decl.requires.length || dependents.length}
        <p class="foot"><a class="btn" href={withQuery(PAGES.processes, { tab: 'requirements', graph: 'types' })}>Requirements graph</a></p>
      {/if}
    {/if}
  </div>
{/if}

<style>
  /* The line under the tabs is the top of the list. */
  [role='tabpanel'] > :global(.list) { border-top: 0; margin-top: -16px; }
  .gap { margin-top: 24px; }
  .none { padding: 14px 8px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border-soft); font-size: 13px; color: var(--muted); }
  .text { max-width: 72ch; margin-bottom: 16px; font-size: 13.5px; line-height: 1.55; color: var(--text-soft); }
  /* Written over several lines here: the list keeps a value's own line breaks, these have none. */
  div > dd { white-space: normal; }
  .takes, .sep { color: var(--muted); }
  .dflt { color: var(--muted-2); }
  .dflt::before { content: '· '; }
  .doc { margin-top: 2px; font-family: var(--font-body); font-size: 12.5px; line-height: 1.5; color: var(--muted); white-space: normal; }
  .doc.first { margin-top: 0; }
  dd a { text-decoration: underline; text-decoration-color: var(--border-2); text-underline-offset: 4px; }
  dd a:hover { color: var(--accent-text); text-decoration-color: currentColor; }
  .text :global(code), .doc :global(code) { font-family: var(--font-data); font-size: 0.92em; background: none; border: 0; padding: 0; color: var(--text-soft); }
  .foot { margin-top: 16px; }
  @media (max-width: 768px) {
    dd a { display: inline-block; padding: 11px 8px; margin: -11px -8px; }
  }
</style>
