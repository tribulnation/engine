# engine-ui

The engine's dashboard: a SvelteKit app, built to static files that the manager serves.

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

## What it is

A slim bar with **Tasks** and **Stacks**, and on `tn engine sim` a **SIM** tag that opens the Simulator; Processes, Metrics, Activity, the Simulator again, the theme and a refresh are behind "⋯". On a phone the bar is a tab bar at the bottom. The dashboard knows nothing about what a task does: it shows what the engine states.

- **Tasks** (`/`): one list. Failed tasks are on top with one line of their error, with the tasks the engine keeps restarting after errors; a healthy task is a dot and a name; stopped ones are behind one row. A filter box searches by name and stack.
- **A task's page**: its mark, one line on its state, Restart and Stop (or Start); Edit params, Activity, its process, Clear logs and Delete behind "⋯" (on a simulator also Kill). A failed task shows its error in full. Tabs: Logs (by run, newest first; the box filters by text, level or logger, and `-word` leaves lines out), Params, and State while it runs.
- **Writes**: a write whose button says all there is to it runs at once (a stop can be taken back from its toast). One that does more shows what it does first, a line per task: stopping or restarting a task that others require, clearing logs, deleting, or anything that detaches a stack.
- **The param form** (start or edit a task, declare or edit a stack) is a page, not a dialog. One text cell per param: the default in grey, `required` in grey, one help line for the cell that has the focus. A list of objects is a table with a column per item (duplicate, remove, add). A param that takes a market, an account, an asset or one of a few values opens a list to pick from; anything can be typed. There is no review step: a changed cell shows what it was, struck, and a click puts it back; the bar counts the changes, shows what is sent as JSON, discards (with undo) and sends. Ctrl+Z undoes typing, picks, added and removed columns and a discard; Ctrl+Enter sends.
- **Stacks**: those that are not as declared first, each with why in one line. A stack's page has its tasks, its declaration and its history. Every stack write asks the engine for its plan first and shows it, a line per task; confirming sends the plan's token, so the engine applies exactly what was shown or answers with the new plan.
- **Processes**: what can run here, and what requires what as a graph (of the live tasks or of the processes; the edge labels are a choice).
- **Metrics**: what is out of band first, then the engine's figures; the tasks', the venues' and each process's own are a tab away, only when something reports them. The filter finds a metric by its name, or the series of a task or an account. A metric's page charts one series live or over a range.
- **Activity**: who started, stopped and changed what, from the engine's stored audit (`GET /api/audit`).
- **Simulator** (only on `tn engine sim`): checks, markets, faults, truth, events.
- **Live feed**: the manager's websocket (`/api/ws`), falling back to polling. When the manager stops answering the bar says so on every page and what the page last knew turns grey; when it never answered, the page says that and offers a retry.
- **Theme**: dark until light or the system's is picked ("⋯"); the choice is remembered.

## Pages and URLs

Every page, tab and filter has a URL, so reload, Back and a pasted link keep the view. The manager answers any path that is no file of the build with the app (`UiFiles` in `manager/api.py`), so deep links open.

| URL | Page |
|---|---|
| `/` and `/tasks?q=&stopped=` | Tasks |
| `/tasks/new?process=<name>` | Start a task (without `process`: pick one first) |
| `/tasks/<process>/<id>?tab=&q=` | One task: `tab` is `logs`, `params` or `state`; `q` filters the log |
| `/tasks/<process>/<id>/edit` | Edit a task's params |
| `/stacks?q=` | Stacks |
| `/stacks/new` | Declare a stack |
| `/stacks/<name>?tab=` | One stack: `tasks`, `declaration` or `history` |
| `/stacks/<name>/edit?task=` | Edit a stack's declaration (`task`: the column to open on) |
| `/processes?tab=&q=&graph=&labels=&alone=` | Processes; `tab=requirements` is the graph, of the live tasks or with `graph=types` of the processes |
| `/processes/<name>?tab=` | One process: `tasks`, `params` or `about` |
| `/metrics?q=&group=` | Metrics: `group` is `engine`, `tasks`, `venues` or `processes` |
| `/metrics?metric=&series=&range=&tab=` | One metric with one of its series: `tab` is `series` or `about` |
| `/activity?q=` | Activity |
| `/sim?tab=&market=&type=&q=` | The simulated venue: `tab` is `checks`, `markets`, `faults`, `truth` or `events` |

Links from before pages had paths (`/#stacks/<name>`, `/#metrics`) still open the page they meant. Build links with the helpers in `src/lib/routes.ts`, and keep view state in the URL with `src/lib/url.ts`.

## Layout of the source

- `src/routes/`: one file per page; `+layout.svelte` holds the feeds, the shell and the two hosts that carry out a write from any page
- `src/lib/pages/<page>/`: what one page is made of, with its own tests
- `src/lib/shell/`: the bar, the phone tab bar, and `TaskActions.svelte`, which carries out what `act(kind, key)` (`src/lib/taskActions.ts`) asks for
- `src/lib/form/`: the param form. `model.ts` is the form as data (sections, cells, changes, what is sent, undo), `text.ts` reads and shows a value as text, `choices.ts` loads what a cell offers to pick, `Cell.svelte` is one cell, `ParamForm.svelte` the tables, `FormPage.svelte` the page and its bar, `TaskForm.svelte` and `StackForm.svelte` the two forms, `ProcessPick.svelte` and `ProcessList.svelte` the choice of a process before them
- `src/lib/ui/`: the shared components (head, list, mark, table, tabs, menu, dialog, sheet, toast, ...); `/dev/components` on the dev server shows them
- `src/lib/components/`: the engine's plan (`PlanView`), the dialog of a stack write (`StackWrite`), the requirements graph, the metric charts
- `src/lib/derive.ts`: marks, short reasons and status wording, in one tested place; `src/lib/live.ts` holds the stores pages read them from
- `src/styles/`: tokens (dark and light), base classes and motion; fonts and the interface's icons are bundled. The only requests to another host are the asset and venue icons that the engine's market listings name, shown in the list a market or asset is picked from

## Motion

One set of timings, as tokens in `src/styles/tokens.css` and as `T` in `src/lib/ui/motion.ts`: 100 ms for hover and focus, 160 ms in and 110 ms out for dialogs and menus, 200 ms in and 140 ms out for a phone's sheets, 180 ms for a row that moves or a tab's underline, 900 ms for the flash of a value that changed. Reduced motion turns all of them off.

Nothing moves on first paint, on a page change or because a poll came in:

- a list's rows settle (`animate:settle` with `listMoves()`) only when that list's own order or membership changes; a long list uses `flipRows()`, which measures each row once per update
- `holdStill()` keeps rows from sliding while a page's first data lands, and `settled` in `src/lib/live.ts` tells a page that tasks and stacks are both in, so it is drawn once and nothing below is pushed down
- a value flashes (`use:flash`) only when it changes after it was first shown

## Configuration

| Variable | Default | Description |
|---|---|---|
| `PUBLIC_MANAGER_URL` | `""` (same origin) | Manager API base URL (baked in at build time). Empty = relative paths (correct for production). |
| `MANAGER_URL` | `http://localhost:3121` | Manager URL for Vite dev proxy only. |
