<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><a href="../tutorial/index.md">Tutorial</a></td>
<td align="center"><a href="../concepts/index.md">Concepts</a></td>
<td align="center"><a href="../strategies/index.md">Strategies</a></td>
<td align="center"><b>Reference</b></td>
<td align="center"><a href="../internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# HTTP API

The manager serves JSON under `/api` on its port (`http://localhost:3121` by default) and the dashboard at `/`. There is no authentication: anyone who can reach the port can start and stop tasks. Keep the default host, `localhost`, or put an authenticating proxy in front.

## Routes

`T` stands for `/api/task/{process}/{id}`.

| Area | Method and path | Purpose |
| --- | --- | --- |
| Health | `GET /api/health` | `{status, processes, tasks, reapply}`; `reapply` is `off`, `running`, `done`, `stopped` or `failed` ([re-apply on start](../concepts/stacks.md#engine-restarts)) |
| Processes | `GET`, `POST /api/processes` | Registered processes with schema, members and graph `declaration`; load one with `{"target": "module:Class"}` |
| Audit | `GET /api/audit?limit=` | Every stack's audit entries and every task's together, newest first: one list, a stack's entry with `stack`, a task's with `process` and `id`; `limit` defaults to 50, at most 500 |
| Tasks | `GET /api/tasks`, `/api/tasks/history` | Active tasks; stored tasks |
| | `GET`, `POST`, `DELETE T` | Get; start with `{"params": {...}}`; stop (`?purge=true` also deletes history and stored durable States) |
| | `POST T/restart` | Restart with new params, or the current ones |
| | `GET T/audit` | Direct starts, restarts and stops of the task: who, when, with what |
| Logs | `GET`, `DELETE T/logs`; `GET T/attempts` | Log rows, paged; clear logs; every attempt |
| Stacks | `GET /api/stacks[/{name}]`, `GET .../audit` | State and drift; who changed it |
| | `PUT`, `DELETE /api/stacks/{name}`, `POST .../pause`, `.../resume` | A plan; with `?confirm=<token>`, carry it out (see [Stacks](../concepts/stacks.md)) |
| | `POST /api/stacks/pause-all`, `/api/stacks/resume-all` | One plan per stack and the batch's token; with `?confirm=<token>`, pause or resume each and return `results` (409 if the batch changed) |
| | `GET /api/stack-kinds` | Registered [stack classes](../concepts/stacks.md#stack-classes): `[{kind, doc, schema}]` |
| Metrics | `GET /api/metrics`, `/badge`, `/history`; `WS /api/metrics/ws` | Definitions and summaries, band counts, one series, live windows |
| Markets | `GET /api/markets[/{account}]` | Catalogue markets for the market picker; under `tn engine sim`, the sim accounts' markets first |
| Assets | `GET /api/assets?q=&limit=`, `/api/assets/{id}` | Catalogue assets for the asset picker: `[{id, symbol, name, icon?, accounts}]` (`icon` only when the catalogue has one), best matches first, then those more accounts trade; without `q`, the traded ones. One asset, or 404 if it isn't catalogued. Under `tn engine sim`, the `[sim.assets]` assets too, by their names, first |
| Live | `WS /api/ws`; `GET /api/streams` | The live feed; `ui` Stream events as SSE |
| Debug | `GET /api/debug/memory` | Manager memory diagnostics |
| Sim | `/api/sim/...` | The Simulator page's routes, only under `tn engine sim` |

## Scopes

An authenticating proxy, such as a node's front door, passes the scopes it verified in `X-TN-Scopes` (comma-separated), after dropping any copy the client sent. A request with that header reaches only what its scopes cover:

| Scope | Reaches |
| --- | --- |
| `read` | Every `GET` route and the websockets |
| `trade` | What `read` reaches, plus the stack writes (`PUT`, `DELETE /api/stacks/{name}`, `.../pause`, `.../resume`, `pause-all`, `resume-all`; a stack of raw `tasks` and a delete with `?release=true` included) and the direct task controls (`POST T`, `POST T/restart`, `DELETE T` without `purge`) |
| none | `POST /api/processes`, `DELETE T/logs`, `/api/debug/memory` and `/api/sim/*`, whatever the scopes |

Anything else gets `403` naming the scope it needs (a websocket is closed with `1008`). A request without the header reaches every route, as before, so the proxy must be the only way in from outside the host. Each route's scope is listed in `tribulnation.engine.manager.scopes.SCOPES`.

The proxy also passes the caller's identity in `X-TN-Actor`, after dropping any copy the client sent; the engine reads it only on requests that carry `X-TN-Scopes`. Direct task controls skip a stack's plan and confirm, so each one that reaches its route is kept in the task's audit (`GET T/audit`), recorded before it runs: its `actor`, the `X-TN-Actor` it came with (`door`, `null` for a local caller), its params (by size only past 4 KB), and its `outcome` (`done`, `refused` with its `error`, or `pending` if the engine stopped meanwhile). If its record can't be written, a start or restart is refused, while a stop goes through and the failure is logged. A scope or validation refusal (`403`, `422`) is not kept. The audit stays after the task, its logs and a purge, and keeps the newest 20,000 entries. Through a front door the task log names the actor as `<actor> via <X-TN-Actor>`, and `?purge=true`, which deletes the task's logs, is refused with `403`.

## MCP

With the `mcp` extra (`pip install "tribulnation-engine[mcp]"`), the manager serves MCP at `/mcp`: streamable HTTP, stateless, JSON responses. Without it, `/mcp` answers `501`. Each tool wraps one route above and sends it the caller's `X-TN-Scopes`, so a tool reaches what its route reaches, with the route's errors and JSON:

- **Read tools**: `get_health`, `list_audit`, `list_stacks`, `get_stack`, `get_stack_audit`, `list_stack_kinds`, `list_tasks`, `list_task_history`, `get_task`, `get_task_logs` (`limit` defaults to 100), `get_task_attempts`, `get_task_audit`, `list_processes`, `list_market_accounts`, `get_market_listing`, `list_assets`, `get_asset`, `get_metrics`, `get_metrics_badge`, `get_metrics_history`.
- **Stack writes** (`trade`): `put_stack`, `pause_stack`, `resume_stack`, `delete_stack`, `pause_all`, `resume_all`. As over HTTP, a call without `confirm` returns the plan and its token, and a call with `confirm` applies it.
- **Direct task controls** (`trade`): `start_task`, `restart_task`, `stop_task`. They act at once, as their routes do, and are kept in the task's audit (`get_task_audit`, a read tool).

Actions are attributed to `mcp:<X-TN-Actor>` (`mcp:local` without it).

A tool takes only the arguments its input schema lists; any other is refused with `422`. A path argument (a stack's `name`, a task's `process` and `id`) is one escaped path segment: a value with `/`, an empty one, `.` or `..` is refused.

`tools/list` leaves out the tools the caller's scopes don't reach. Code loading, clearing logs, debug and the Simulator page have no tools. Requests must carry a loopback `Host` (`localhost`, `127.0.0.1` or `[::1]`), so a proxy forwards to the engine as `localhost`. Add the engine to Claude Code with `claude mcp add --transport http engine http://localhost:3121/mcp`.

## Tasks

A task is `{process, id, key, status, params, start, attempt, stop_reason, error, traceback, started_at, stopped_at}`. `start` counts the key's starts across manager restarts; `attempt` counts attempts within the current start. Live tasks also carry `states`, `targets` (the tasks their requirements resolve to) and, with workers, `worker`. Long values arrive as a preview with `truncated: true`.

Errors:

- **404**: unknown process or task.
- **409**: `AlreadyRunning`, `PlacementConflict`, `UnmetDependency` (with `missing`), `ParamsConflict` (with `running` and `requested`).
- **422**: invalid params, or `DependencyCycle` (with `cycle`).

## Stacks

`PUT /api/stacks/{name}` takes `{"tasks": [...]}` for a plain stack, or `{"kind": ..., "params": {...}}` for a class stack, plus `owner`, `labels` and `description`. Sending both, a `kind` without `params`, or an unknown key is a `422`. Sending `tasks` for a class stack is the error `engine.stack-kind-change`; to make it plain, delete it and create it again. A client should send `kind` only to an engine whose OpenAPI schema (`/openapi.json`) has `kind` in `StackReq`: an engine older than 0.13.0 reads such a body as an empty task list.

`GET /api/stack-kinds` lists each kind with its class's own docstring (`doc`, or `null`) and its params' JSON schema, where every object refuses unknown keys.

## The live feed

`/api/ws` sends JSON messages typed by `t`. It opens with `snapshot` and `stacks`, then sends `task_update`, `task_end`, `log`, `control`, `state`, `stack` and `stack_removed` in publish order, with `ping` when idle. A client that falls behind is disconnected and gets a fresh snapshot on reconnect, rather than a feed with gaps.

Streams declared with `ui=True` forward their events too: select them on the websocket with `?streams=<process>/<id>:<name>,...` (shell patterns), or read them as SSE from `GET /api/streams?task=<process>/<id>&name=<name>`. Nothing is replayed, and a consumer that falls behind loses events and is told how many with a `dropped` message.

## Control actions

Every `start`, `auto-start`, `stop`, `auto-stop` and `restart` becomes one line in the task's log, such as `stop maker/btc by api`, and a `control` event; direct task controls over the API are also kept in the task's audit (see Scopes). Routes that change tasks take `?actor=` (default `api`). The actor is a label, not an identity: a task key for a task acting through `self.tasks`, `cli` and `ui` for `tn engine task` and the dashboard, `config` for `[[tasks]]` at startup, `engine` for a stack re-apply at startup, `runtime` for auto-stops, `stack:<name> by <actor>` for a stack applied, paused, resumed or deleted by `<actor>`, and `sim` for scripted kills.

<!-- next -->

---

← [Configuration](configuration.md) · **Next:** [Python API](python.md) →

<!-- /next -->
