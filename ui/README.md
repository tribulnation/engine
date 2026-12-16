# engine-ui

SvelteKit front-end for the trading engine manager. Replaces the single-page `static/index.html` with a proper component-based build.

## Requirements

- Node.js 18+
- npm 9+
- A running engine manager (default: `http://localhost:3121`)

## Development

```bash
cd ui
npm install
npm run dev
```

The dev server starts at **http://localhost:5173**. API calls (`/api/*`, including the websocket) are proxied to the manager at `http://localhost:3121` via Vite's proxy config. To use a different manager address, set `MANAGER_URL` before starting:

```bash
MANAGER_URL=http://myhost:3121 npm run dev
```

## Production build

```bash
npm run build
```

The static build is written to `lib/src/tribulnation/engine/ui/` (gitignored), which the Python package ships as package data and the manager serves at `/`.

## Type-checking and tests

```bash
npm run check
npm test
```

Tests are vitest: `src/**/*.test.ts`, with params schemas under `src/lib/fixtures/` (`stack-kinds.json` is a `/api/stack-kinds` answer for a HedgeGroup-like kind). Component tests mount Svelte in jsdom.

## Features

- **Live feed**: the manager's websocket (`/api/ws`), falling back to polling every 2s while it's unreachable
- **Task list**: Live and History sections, with status (`starting`, `waiting`, `running`, `stopping`, `stopped`, `error`), attempt and stop reason
- **Task detail**: status, attempt, uptime, stop reason, params, error with traceback, and the requirements a `waiting` task waits for
- **Logs**: level filter, follow toggle, click a logger to hide it, paging to older rows
- **Attempts**: every attempt with its duration, error and expandable traceback
- **Activity**: attributed control actions (who started, stopped or restarted what) from the feed, globally and per task
- **Control**: start, stop, restart, modify params and restart, clear logs and restart, delete; actions are attributed to `ui`. Start errors list the unmet dependencies and highlight invalid fields
- **Market picker**: `MarketId` params get a Browse button that builds `account:exchange:market` from the SDK's listings; `AccountId` and `ExchangeId` params use the same picker, stopping at `account` or `account:exchange`; `MarketSpec` params add a multiplier input that a catalogue pick fills in; lists, sets and dicts of these get one picker row per item
- **Lists of objects**: a list param whose items are objects (e.g. `list[HedgeSpec]`) is edited as rows, one per item, each with an input per field of the item, by the same rules as top-level params (so a `MarketSpec` field gets its picker, and lists of objects nest). Clearing a field leaves it out of its item, so it takes its default; keys no field covers, and items that aren't objects, are kept as they are
- **Tagged unions**: a field or list item that is one of several models told apart by a tag (a pydantic discriminated union, e.g. `list[MultiMaker | ASMaker]` on `process`) gets a segmented picker for the tag, then the picked model's inputs by the rules above; switching keeps the fields the models share, the tag is always sent, and issues whose `loc` names the variant (`['makers', 0, 'multi-maker', 'market']`) land on its inputs. A shared nested model (each maker's `params`) keeps only the keys the new model has too
- **Folded models**: an optional nested model of more than six fields, none required (a process's tuning `params`), folds behind a `N fields · all default` line until something in it is set, or an issue or unfinished input lands in it
- **Nested objects, JSON and decimals**: a nested model gets an input per field, in a box; a free dict or a list of plain values is edited as JSON; a decimal (`number` or `string` in the schema) is typed as text and sent as a string, so it keeps its digits; a `pattern` or `format` shows as a hint on a text field
- **Class stacks**: New stack picks plain tasks or a kind from `/api/stack-kinds`; a class stack is edited through its kind's params form (by the rules above) instead of the task editor, sends only the fields that differ from their defaults, and shows each `engine.invalid-stack-params` error on the field at its `loc` path (issues no field shows are listed on top). The stack's page shows its kind and params; the plan shows the expanded tasks
- **Stacks**: the stacks that need a look first (failed, drifted, detached by a hand takeover, a pause with a task running), each with why in a few words; a stack's page shows what isn't as declared beside the action that puts it right, its tasks (declared params beside running ones, linked to each task) and its history of applies, pauses, takeovers and removals. Every write (edit params, add or remove tasks, create, pause, resume or apply again, release, remove) shows the engine's plan first: findings by severity, with a reason input for each block a validator raised (engine checks can't be overridden), and the steps in the order they run with their diffs; confirming sends the plan's token, and a plan that changed in between comes back marked for review. Pause's plan stops every task of the stack, dependents first (e.g. makers, then the hedger). The page and the open stack live in the URL (`#stacks/<name>`). A task of a stack links to it, and stopping one (or starting or restarting one while its stack is paused) asks first, since that detaches the stack; a paused stack with a task running offers Pause again
- **Processes**: params, requirements, states, streams, RPCs, restart policy (with its limit) and live tasks per process
- **Themes**: follows the OS light/dark preference; the header button cycles system, light and dark

## Configuration

| Variable | Default | Description |
|---|---|---|
| `PUBLIC_MANAGER_URL` | `""` (same origin) | Manager API base URL (baked in at build time). Empty = relative paths (correct for production). |
| `MANAGER_URL` | `http://localhost:3121` | Manager URL for Vite dev proxy only. |
