<!-- The frame around every page: a slim bar with Tasks and Stacks, and everything else behind "⋯" (the other pages, the
     colour mode: the system's, light or dark, and a refresh). On a phone the bar is a tab bar at the bottom: Tasks, Stacks, More. A dot on a nav entry
     says that list holds something broken. The bar says nothing about the engine unless it is simulated or the page
     lost it: then it says so on every page, and what the page last knew turns grey. "Sim" leads to the simulator's
     page, with the same dot while one of its checks fails. An engine that answers with errors is not one that does
     not answer: its error is said. -->
<script lang="ts">
  import { base } from '$app/paths'
  import { page } from '$app/stores'
  import Icon from '$lib/ui/Icon.svelte'
  import Menu from '$lib/ui/Menu.svelte'
  import type { MenuItem } from '$lib/ui/Menu.svelte'
  import Sheet from '$lib/ui/Sheet.svelte'
  import Toasts from '$lib/ui/Toasts.svelte'
  import { conn, engineSaid, trouble } from '$lib/live'
  import { PAGES, pageOf } from '$lib/routes'
  import { failingChecks, simEnabled } from '$lib/sim'
  import { lastRefresh, loaded } from '$lib/stores'
  import { cycleTheme, theme } from '$lib/theme'
  import ErrorState from '$lib/ui/ErrorState.svelte'

  /** Asks the manager for everything again now */
  export let refresh: () => Promise<void>

  const MAIN = [
    { id: 'tasks', label: 'Tasks', icon: 'list-checks', href: PAGES.tasks },
    { id: 'stacks', label: 'Stacks', icon: 'stack', href: PAGES.stacks },
  ] as const

  let more = false
  let retrying = false
  let content: HTMLElement

  $: here = pageOf($page.url.pathname)
  $: offline = $conn === 'offline'
  $: lostWords = $engineSaid ? `The engine answers with an error (${$engineSaid})` : $loaded ? `The engine has not answered since ${$lastRefresh}` : 'The engine has not answered yet'
  // Following a link closes the sheet it was in.
  $: $page.url, (more = false)

  /** The pages that are not in the bar, then what else the shell can do. */
  $: items = [
    { id: 'processes', label: 'Processes', href: base + PAGES.processes, checked: here === 'processes' },
    { id: 'metrics', label: 'Metrics', href: base + PAGES.metrics, checked: here === 'metrics' },
    { id: 'activity', label: 'Activity', href: base + PAGES.activity, checked: here === 'activity' },
    ...($simEnabled ? [{
      id: 'sim', label: $failingChecks > 0 ? `Simulator, ${$failingChecks} failing check${$failingChecks === 1 ? '' : 's'}` : 'Simulator',
      href: base + PAGES.sim, checked: here === 'sim',
    }] : []),
    { id: 'theme', label: `Theme: ${$theme}`, rule: true },
    { id: 'refresh', label: 'Refresh now' },
  ] satisfies MenuItem[]

  /** A busy button does nothing when pressed again. `aria-busy` stops the pointer in CSS; this stops Enter and Space. */
  function inert(e: MouseEvent) {
    if (!(e.target instanceof Element) || !e.target.closest('button[aria-busy="true"]')) return
    e.preventDefault()
    e.stopPropagation()
  }

  async function retry() {
    retrying = true
    // Long enough to be seen when the manager answers at once.
    await Promise.all([refresh(), new Promise(r => setTimeout(r, 400))])
    retrying = false
  }

  function pick(id: string) {
    if (id === 'theme') cycleTheme()
    else void retry()
  }
</script>

<svelte:window on:click|capture={inert} />

<a class="btn skip" href="#content" on:click|preventDefault={() => content.focus()}>Skip to content</a>

<div class="shell" class:offline class:stale={offline && $loaded}>
  <header class="bar" class:bare={!offline && $conn !== 'reconnecting' && !$simEnabled}>
    <div class="in">
      <a class="brand" href="{base}/">Engine</a>
      <nav aria-label="Main">
        {#each MAIN as item (item.id)}
          <a href="{base}{item.href}" aria-current={here === item.id ? 'page' : undefined}>
            {item.label}{#if here !== item.id && $trouble[item.id]}<span class="pip" role="img" aria-label="something failed"></span>{/if}
          </a>
        {/each}
      </nav>
      <span class="tags">
        {#if offline}
          <button type="button" class="tag off" aria-busy={retrying} on:click={retry} title="{lostWords}. Press to try again.">Offline</button>
        {:else if $conn === 'reconnecting'}
          <span class="tag" role="status">Reconnecting</span>
        {/if}
        {#if $simEnabled}
          <a class="sim" href="{base}{PAGES.sim}" title="Simulated venue: no real orders" aria-current={here === 'sim' ? 'page' : undefined}>
            <span class="tag">Sim</span>{#if here !== 'sim' && $failingChecks > 0}<span class="pip" role="img" aria-label="{$failingChecks} failing check{$failingChecks === 1 ? '' : 's'}"></span>{/if}
          </a>
        {/if}
      </span>
      <span class="menu"><Menu {items} label="More" on:select={e => pick(e.detail)} /></span>
    </div>
  </header>

  <main class="content" id="content" tabindex="-1" bind:this={content}>
    <!-- The engine never answered: there is nothing of it to show, on any page. -->
    {#if offline && !$loaded}
      <ErrorState title={$engineSaid ? 'The engine answers with an error' : 'The engine does not answer'} message={$engineSaid} busy={retrying} on:retry={retry} />
    {:else}
      <slot />
    {/if}
  </main>
</div>

<nav class="tabbar" aria-label="Main" data-tabbar>
  {#each MAIN as item (item.id)}
    <a class:on={here === item.id && !more} href="{base}{item.href}" aria-current={here === item.id ? 'page' : undefined}>
      <Icon name={item.icon} size={20} />
      <span>{item.label}</span>
      {#if here !== item.id && $trouble[item.id]}<span class="pip" role="img" aria-label="something failed"></span>{/if}
    </a>
  {/each}
  <button type="button" class:on={more || (here !== 'tasks' && here !== 'stacks' && here !== null)} aria-haspopup="dialog" aria-expanded={more} on:click={() => { more = !more }}>
    <Icon name="dots-three" size={20} />
    <span>More</span>
  </button>
</nav>

{#if more}
  <Sheet label="More" on:close={() => { more = false }}>
    {#each items as item (item.id)}
      {#if item.href}
        <a class="s-item" class:on={item.checked} href={item.href} aria-current={item.checked ? 'page' : undefined}>{item.label}</a>
      {:else}
        <!-- The sheet stays until a refresh is done: its item is the only place a phone shows it running. -->
        <button type="button" class="s-item" class:rule={item.rule} aria-busy={item.id === 'refresh' && retrying}
          on:click={async () => { if (item.id === 'theme') cycleTheme(); else { await retry(); more = false } }}>{item.label}</button>
      {/if}
    {/each}
  </Sheet>
{/if}

<Toasts />

<style>
  /* The first Tab stop of every page; out of sight until it has the focus. */
  .skip { position: fixed; top: 8px; left: 8px; z-index: var(--z-toast); background: var(--surface); }
  .skip:not(:focus) { clip-path: inset(50%); width: 1px; height: 1px; padding: 0; border: 0; overflow: hidden; }
  .content:focus { outline: 0; }

  /* `--sticky-top` is where a sticky part of a page starts: under the bar, which stays. */
  .shell { min-height: 100dvh; --sticky-top: var(--bar-height); }
  .bar { position: sticky; top: 0; z-index: var(--z-chrome); height: var(--bar-height); background: var(--bg); border-bottom: 1px solid var(--border); }
  .in, .content { max-width: calc(var(--page-width) + 2 * var(--pad-x)); margin: 0 auto; padding-left: var(--pad-x); padding-right: var(--pad-x); }
  .in { height: 100%; display: flex; align-items: center; gap: 28px; }
  .content { padding-top: var(--pad-top); padding-bottom: var(--pad-bottom); }
  .brand { font-family: var(--font-data); font-weight: 700; font-size: 15px; letter-spacing: -0.02em; }
  .bar nav { display: flex; gap: 4px; flex: 1; }
  .bar nav a {
    display: inline-flex; align-items: center; gap: 7px; height: 32px; padding: 0 10px;
    font-size: 13px; color: var(--muted); border-radius: var(--radius); transition: color var(--t-fast);
  }
  .bar nav a:hover { color: var(--text); }
  .bar nav a[aria-current] { color: var(--accent-text); }
  .bar nav a[aria-current]::before { content: '›'; font-family: var(--font-data); }
  .pip { width: 6px; height: 6px; border-radius: 50%; background: var(--red); }
  .tags { display: inline-flex; align-items: center; gap: 6px; }
  /* The tag is small; the link around it is a full target. */
  .sim { display: inline-flex; align-items: center; gap: 6px; min-height: 32px; padding: 0 4px; border-radius: var(--radius); }
  .sim:hover .tag { background: var(--yellow-soft); }
  .tag {
    font-family: var(--font-data); font-size: 10.5px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; line-height: 16px;
    padding: 0 6px; border: 1px solid color-mix(in srgb, var(--yellow) 50%, transparent); border-radius: var(--radius); color: var(--yellow-text);
  }
  .tag.off { position: relative; border-color: var(--red); background: var(--red); color: var(--bg); }
  /* The tag is small; its target is not. */
  .tag.off::before { content: ''; position: absolute; inset: -12px -8px; }
  .tag.off[aria-busy='true'] { opacity: 0.6; }

  /* A page that lost the engine shows what it last knew, greyed. */
  .offline .bar { border-bottom-color: var(--red); }
  /* The grey is laid over the page, not put on it as a filter: a filter would take the menus and lists that open inside out of their place in the window. */
  .stale .content { opacity: 0.5; }
  .stale .content::after { content: ''; position: fixed; inset: 0; z-index: 1; backdrop-filter: grayscale(1); pointer-events: none; }

  .tabbar { display: none; }

  @media (max-width: 768px) {
    .shell { --sticky-top: 0px; padding-bottom: calc(var(--tabbar-height) + env(safe-area-inset-bottom)); }
    /* No bar on a phone, only its tags: they scroll away, unless the connection is lost. */
    .bar { position: static; height: auto; border-bottom: 0; }
    .bar.bare, .brand, .bar nav, .menu { display: none; }
    .in { height: auto; padding-top: 12px; }
    .offline { --sticky-top: 44px; }
    .offline .bar { position: sticky; top: 0; height: 44px; border-bottom: 1px solid var(--red); }
    .offline .in { height: 100%; padding-top: 0; }
    .sim { min-width: 40px; min-height: 40px; margin: -12px 0 -12px -4px; }
    .tabbar {
      display: grid; grid-template-columns: repeat(3, 1fr); position: fixed; inset: auto 0 0 0; z-index: var(--z-chrome);
      height: calc(var(--tabbar-height) + env(safe-area-inset-bottom)); padding-bottom: env(safe-area-inset-bottom);
      background: var(--bg); border-top: 1px solid var(--border);
    }
    .tabbar a, .tabbar button {
      position: relative; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 3px;
      font-size: 11px; color: var(--muted); transition: color var(--t-fast);
    }
    .tabbar .on { color: var(--accent-text); }
    .tabbar .pip { position: absolute; top: 9px; left: calc(50% + 9px); }
    .s-item { display: flex; align-items: center; width: 100%; min-height: 46px; padding: 0 14px; font-size: 14.5px; color: var(--text-soft); border-radius: var(--radius); }
    .s-item.on { color: var(--accent-text); }
    .s-item.rule { margin-top: 8px; border-top: 1px solid var(--border); border-radius: 0; padding-top: 8px; min-height: 54px; }
  }
</style>
