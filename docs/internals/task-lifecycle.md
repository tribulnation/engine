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

# How a Task Runs

This page follows one start through the runtime (`runtime/`), from the request to a finished task.

## From a request to a plan

Every start, from the API, another task, a stack or `[[tasks]]`, arrives at `Runtime.start` (with workers, `Coordinator.start` places it first: [Workers and the Wire](workers.md#starting-across-workers)). It calls `launch`, which never awaits, so two starts of one key can't both pass its checks:

1. `register` makes the class and every class it requires known by name, refusing cycles (`DependencyCycle`).
2. `coerce_params` validates the params, and `ensure_free` raises `AlreadyRunning` if the key's task is active, still cleaning up or still running an abandoned run.
3. `resolve_targets` runs the key functions on a bare instance that holds only the params and id. The result, `Task.targets`, depends only on those, so it is fixed for the life of the task record.
4. `Graph.plan` decides what to auto-start, and `auto_start` spawns it deepest first with `explicit=False`; one blocked key refuses the whole start.
5. `spawn` replaces any finished record, raises each target's auto-stop grace, cancels a pending auto-stop on it and starts `supervise` in its own asyncio task.

`Graph.plan` leaves alone a target that is restarting or already launched by this attempt, uses an active one as it is (other params raise `ParamsConflict`), starts a missing one with the requested params or its defaults, and otherwise lists it in one `UnmetDependency`, or skips it if only optional requirements reach it.

## Task records and attempts

A `Task` lives for one start, an `Attempt` for one run.

| `Task` | `Attempt` |
| --- | --- |
| `params`, `targets`, `explicit`: fixed | `number`: the task's attempt count at creation |
| `status`: changed only by `set_status` in a Runtime (a coordinator's records mirror their worker's) | `cells`, `publishers`: fresh States and Streams |
| `attempts`, `policy_attempts`, `consecutive`, `restarts`: counters | `instance`: a new object |
| `stop_requested`, `stop_reason`, `error`, `traceback` | `edges`: empty until requirements bind |
| `grace`: only grows | `launched`: keys this attempt auto-started |

The restart budgets (`policy_attempts`, `restarts`) reset only with a new record. `new_attempt` builds the cells, publishers and a `LocalBinding`, then calls `construct`, which sets `sdk`, `log`, `params` and `binding` before `__init__()`. The manager's `AttemptTracker` numbers stored attempts by start and attempt.

## Waiting

`run_attempt` begins with `wait_bound`, which loops: give up if a stop was requested, re-plan inactive requirements, then try `Graph.bind`, which binds every requirement or none. The deadline, `waiting_timeout` (30 s), is set once per attempt; a timeout or failed re-plan ends the attempt as an error, without cleanup. Waiters sleep on one shared `asyncio.Event`, which `Events.notify` sets and replaces on every status change, State update and stop request.

## Running and ending

`enter_attempt` makes the attempt `current` for logging and RPCs and, with metrics on, installs the SDK Context that meters venue calls. `run()` then runs as its own asyncio task. However it ends, `left_running` sets `stopping` and cuts every requirement bound to the attempt. `clean_up` runs `shutdown(reason)` within `shutdown_timeout`, unless the process has loops or handlers and its `setup()` did not return (`run_declared` marks the instance once it does); an overrun is kept as `late_cleanup` and blocks the key. `released` drops the attempt's own requirements and closes its Streams, and `supervise` finishes, recovers or restarts ([Supervision](../concepts/supervision.md#restart-policy)).

<!-- next -->

---

← [Internals](index.md) · **Next:** [Manager and Storage](manager.md) →

<!-- /next -->
