<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><a href="../tutorial/index.md">Tutorial</a></td>
<td align="center"><b>Concepts</b></td>
<td align="center"><a href="../strategies/index.md">Strategies</a></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><a href="../internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# Supervision

Each task key has one supervisor, which runs the task's attempts until the task ends. A stop or a lost requirement cancels the current run, never the supervisor: it runs the cleanup and decides what comes next.

To watch it happen, the tutorial fails a task by hand in [Restarts and `shutdown()`](../tutorial/restarts.md) and on a schedule in [Rehearse with faults](../tutorial/faults.md).

## Statuses

| Status | Meaning |
| --- | --- |
| `starting` | An attempt is scheduled but not started, including during a restart delay |
| `waiting` | The attempt waits for its requirements to hold |
| `running` | Inside `run()` |
| `stopping` | `shutdown(reason)` is running |
| `stopped` | Ended by a stop, engine shutdown, or a `run()` that returned with no restart due |
| `error` | Ended by an error, with no restart left |

![The task status machine. starting goes to running when every requirement already holds, or to waiting. waiting goes to running once they hold, to stopped on a stop, and ends the attempt as an error on waiting_timeout, after which the restart policy gives starting or error. running always goes to stopping. stopping goes to stopped, error, or back to starting for a restart or a recovery. stopped and error are final.](media/task-status.svg)

A wait longer than 30 s ends the attempt as an error, and the restart policy decides what follows. `stopped` and `error` are final for that task record: a later start, explicit or automatic, makes a new record.

## Restart policy

```python
restart = RestartPolicy(on='error', delay=5, backoff=2, max_delay=120,
                        limit=RestartLimit(max_restarts=5, within=60))
```

| Field | Default | Meaning |
| --- | --- | --- |
| `on` | `'never'` | `'never'`, `'error'` or `'always'`; under `'error'`, a `run()` that returns is done |
| `delay` | `0` | Seconds before a restart |
| `backoff` | `1` | Factor applied to `delay` per consecutive restart |
| `max_delay` | `None` | Cap on the backed-off delay |
| `reset_after` | `60` | Seconds an attempt must run for the backoff count to start over |
| `jitter` | `0` | Fraction the delay is spread by at random, each way (`0.5`: 50-150%), so tasks that fail together restart apart |
| `max_attempts` | `None` | Total policy-driven attempts per task record, the first included; recoveries after a lost requirement don't count, though the task's attempt number includes them |
| `limit` | `None` | `RestartLimit(max_restarts, within)`: at most that many restarts in any rolling `within` seconds |

Before the n-th consecutive restart the supervisor waits `min(delay * backoff ** (n - 1), max_delay)`, so a task that crashes once a day always waits the first delay while a crash loop backs off. With `jitter`, each wait is then multiplied by a random factor between `1 - jitter` and `1 + jitter`: tasks that fail at the same moment, such as every hedger on a venue socket that dropped, come back spread out instead of all at once. A task past either budget ends as `error` at once. Only a new task record (an explicit start, a restart or an auto-start) resets the budgets and the backoff. An `__init__` that raises ends the task as `error` with no restart, whatever the policy.

## Cleanup

`shutdown(reason)` runs once for every attempt that reached `running`, before any restart, unless its `setup()` raised or was cancelled ([Loops and handlers](processes.md#loops-and-handlers)):

| Reason | Means |
| --- | --- |
| `requested` | an explicit stop, an auto-stop, or `run()` returning |
| `error` | `run()` raised |
| `dependency` | a hard requirement stopped holding |
| `shutdown` | the engine is stopping |

It runs out of reach of stop requests, within the process's `shutdown_timeout` (10 s by default). If it overruns, it is cancelled, the task ends `stopped`, and the key can't start again until the late cleanup has finished. If it raises, the policy treats that like an error from `run()`.

A stop cancels `run()`, again every 0.25 s until it ends, so `run()` must let `CancelledError` propagate. A run still going after `stop_timeout` (5 s by default) is abandoned: the task ends as `error`, and the key can't start again until the run returns.

A restart resets memory, not the venue. Orders and positions survive a crash, and a killed engine runs no `shutdown()` at all, so `run()` or `setup()` must read the venue's open orders and positions before it trades.

## Stops

**Explicit stops cascade.** Stopping a task first stops every task that requires it, directly or transitively, dependents first, with reason `requested`. Each cascaded stop is attributed, as in `stop maker/eth by api (requires hedger/eth)`. The cascade follows hard requirements only: a task that requires the target optionally keeps running. What the stopped task itself requires is not stopped, only auto-stopped later.

**Nothing else cascades.** `restart()` stops the task and starts it again while holding its key, so dependents lose it and recover; it also makes an auto-started task explicit. Crashes and auto-stops don't cascade.

**Engine shutdown** cancels pending auto-stops, then stops every task in layers, dependents before the tasks they require, with reason `shutdown`.

## Auto-stop

An auto-started task that nothing needs any more is stopped after a grace period, so a dependent that comes back soon finds it still running. Explicitly started tasks are never auto-stopped. A task is needed while any active task requires it, hard or optional, including tasks that are `starting`, `waiting` or `stopping`.

The grace is the process's `unneeded_grace` (30 s when `None`), or the longest restart delay of the dependents started for it if that is longer. A new dependent cancels a pending auto-stop; a dependent that outwaits the grace auto-starts the target again on its next attempt.

<!-- next -->

---

← [Requirements and Handles](requirements.md) · **Next:** [Gateway and Workers](workers.md) →

<!-- /next -->
