<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><a href="../tutorial/index.md">Tutorial</a></td>
<td align="center"><a href="../concepts/index.md">Concepts</a></td>
<td align="center"><a href="../strategies/index.md">Strategies</a></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><b>Internals</b></td>
</tr></table>
<!-- /github-only -->

# Module Map

How `tribulnation.engine` is split into packages, and which way the imports between them may run.

## Import rules

- `process` imports no other engine package except `metrics` (declarations and loop timing), and never `runtime`: its descriptors reach the runtime only through the `Binding` protocol.
- `runtime` imports only `process` and `metrics`.
- `stacks` imports only `process` and `runtime`, and `stacks.model` depends only on `process`. The engine knows tasks, params, requirements and statuses, nothing about what a strategy needs.
- `manager` never imports `sim`. The sim mounts its routes by handing the manager an `APIRouter`, and only `tn engine sim` builds it.
- `analysis` imports strategy code and the runtime's planning, and is used only by the CLI and by the manager, for the graph JSON and metric explanations.
- `cli` imports the rest lazily, inside each command. `event_loop` imports neither pydantic nor the SDK, so `workers.pool` can use it without importing `config`.

## Packages

| Package | Responsibility |
| --- | --- |
| `process` | What strategy code imports: `Process`, its members, requirements and handles, definition-time checks, the default `run()` |
| `runtime` | Running tasks in one process: planning, attempts, restarts, stops and the local handles |
| `workers` | Spreading tasks over worker processes behind the `Runtime` interface |
| `manager` | The long-running engine: persistence, config tasks, the HTTP API and the dashboard feeds |
| `stacks` | Stack plans, applying and drift, without HTTP or a store |
| `analysis` | `tn engine check` and the graph JSON, read from classes and their source |
| `metrics` | Metric declarations, emitting and flushing, built-in metrics and venue metering |
| `sim` | Simulated venues for tests and `tn engine sim` |
| `cli` | The `tn engine` commands |
| `client` | `TradingEngine`: the SDK gateway proxy plus a client for the task manager |
| top-level `config`, `event_loop`, `diagnostics`, `stalls`, `gc_tuning` | `engine.toml`, the event loop factory, loop and memory instrumentation, the loop stall sampler, GC tuning |

<!-- next -->

---

← [Workers and the Wire](workers.md)

<!-- /next -->
