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

# Upgrading

What changes when you move an engine project or database from an older release.

## From 0.14.1

Nothing to change. Fixes:

1. **Plan tokens are keyed:** a stack plan's `confirm` token is now an HMAC with a secret the engine makes at start, not a plain hash of the plan, so anyone who could read a plan could no longer compute its token. A token made before an engine restart gets a `409` with the new plan; plan again and confirm that ([Stacks](../concepts/stacks.md)).
2. **Workers freeze the GC before tasks start:** a worker no longer freezes 60 s in, which kept a restarted task's old attempt in memory for good. `[daemon.gc] freeze_delay` now applies to the manager and the gateway only ([Metrics](../concepts/metrics.md#tuning-the-loop)).
3. **Fewer disk writes from the stores:** `engine.db` and the metrics file checkpoint their WAL every 16,000 pages instead of 1,000, and `engine.db` now syncs like the metrics file (`synchronous=NORMAL`, no fsync per commit). Each `-wal` file now sits at up to about 128 MB; a larger one left by an older engine shrinks after its next checkpoint. A power loss or OS crash can drop the last commits (task updates, log lines) but doesn't corrupt either file; a manager crash loses nothing ([The Manager](../internals/manager.md#enginedb)).
4. **Task logs are stored in batches:** `[daemon.logs] batch_interval` defaults to 5 s (was 0.5), one commit per batch. The live feed still shows each line at once, and a stop or an API read of logs or log counts stores what is queued first, but a crash loses up to the last 5 s of stored lines. `engine.db` drops the `task_logs` attempt index, so reads filtered by attempt and the attempts' log counts walk the task's rows: about 0.05 to 0.1 s for a task with 70k rows.
5. **Metrics history resets once:** the metrics file now stores points in time order, which cuts its disk writes about 60 times. On the first start an older `<db stem>.metrics.db` is emptied, with a warning in the log; the task store is not touched. To go back to 0.14.1 or older, delete `<db stem>.metrics.db` and its `-wal` and `-shm` files first.

New:

1. **Loop stall lines:** the manager, the gateway and workers log one WARNING through `tribulnation.engine.diagnostics` when the event loop is held for more than 50 ms, with the stack that held it, at most one per 10 s ([Metrics](../concepts/metrics.md#diagnostics)).

## From 0.14.0

Nothing to change. New:

1. **Built-in strategies:** `pip install "tribulnation-engine[strategies]"` installs [`tribulnation-strategies`](../strategies/index.md) 0.1.0, with `spread-watch` and `dca`, and `tn engine init` then lists them in `engine.toml`'s `processes`. Listed strategies are loaded, not started.
2. **`tn engine init` scaffolds `processes/`:** the example process is now `processes/depth_listener.py` (`processes.depth_listener:DepthListener`). Existing projects are not touched.
3. **Simulator markets in the market picker:** under `tn engine sim`, the picker lists the simulator's accounts and markets ([CLI](cli.md#rehearsing-on-the-simulator)).
4. **`cancel_all_after` metrics:** `Market.cancel_all_after` (SDK 4.7) is timed as a venue write in the `venue.*` built-ins ([Metrics](../concepts/metrics.md)).
5. **Tutorial:** a step-by-step [tutorial](../tutorial/index.md) on the simulator, loops first, with `run()` as the full-control step.

## From 0.13.1

Nothing to change. New:

1. **`AssetId` params:** `AssetId` (exported from `tribulnation.engine`) is a catalogue asset ID such as `bitcoin`, a plain string checked for its shape only ([Processes](../concepts/processes.md)). `GET /api/assets?q=` searches the loaded catalogue's assets by ID, symbol or name, and `GET /api/assets/{id}` names one ([HTTP API](http-api.md)).
2. **Dashboard params form:** class stacks and the task start form get a typed, hierarchical form generated from the params model: nested models, lists of models and tagged unions of models (a picker for the tag), an asset picker for `AssetId` fields whose markets then come first in market pickers, and long optional models folded away ([Stacks](../concepts/stacks.md)). It sends only the fields that differ from their defaults, as before.

## From 0.13.0

Nothing to change. One fix:

1. **Optional watches:** a `watch` (or `wake_on`) on an optional requirement could stop updating after the target was lost and came back within one event-loop step, as when a key restarts on another worker and the dependent's worker lags ([Requirements](../concepts/requirements.md#optional-requirements)). It yielded the lost attempt's last value, then nothing, until the target's next loss. It now waits for the target and follows the new attempt.

## From 0.12

Stack validation is gone: whatever writes a stack checks whether it makes sense for the strategy before applying it. Stacks can now be declared as classes, a kind with params, next to plain task lists.

1. **Validators:** `validate_stack` hooks are no longer called; delete them. `Finding.severity`, `Override`, `StackValidator`, `ValidationContext`, `StackView`, `LiveView` and `StateReader` are removed.
2. **Plans:** `errors` (which block applying) and `warnings` (which don't) replace `findings` and `overrides`. A finding is `{id, message, data, level}`.
3. **Overrides:** request bodies, `StackClient` methods and `tn engine stack` no longer take them (`--override` is gone).
4. **Config:** `[daemon.stacks] validator_timeout` and `reapply_wait` are gone and ignored if present. Re-apply on start is one pass: a stack whose plan has errors is `failed` at once, and it no longer starts requirements first (0.12.1's priming is reverted).
5. **Store:** no migration; 0.12 and 0.13 open each other's database. Audit entries written by 0.12 show their plans without findings or overrides; the raw entries in `engine.db` keep them.
6. **Rolling back:** an older engine reads a class stack as a plain one, with the tasks it last expanded to, and drops its `kind` and `params` when it saves it. After moving forward again, re-apply such stacks with their kind and params.
7. **Stack requests:** `PUT /api/stacks/{name}` takes `{tasks}` or `{kind, params}` and refuses unknown keys. Plain stacks are unchanged. Sending `tasks` for a class stack is refused (`engine.stack-kind-change`): to make it plain, delete it and create it again.
8. **Clients:** `StackClient` and `tn engine stack` send `kind` and `params` only to an engine that takes them (0.13.0 or newer), and raise `ClassStacksUnsupported` otherwise: an older engine would read the body as an empty task list. Plain stacks work with either.
9. **`TradingEngine`:** it has a third field, `stacks`. Code that builds it directly passes a `StackClient` too: `TradingEngine(sdk, task, StackClient(api_url, HttpClient()))`. `TradingEngine.at` is unchanged.
10. **Stack actors:** a stack's starts, stops and restarts are attributed to `stack:<name> by <actor>`, where `<actor>` applied, paused, resumed or deleted it (`engine` for a re-apply at startup), instead of `stack:<name>`. Anything that matches the actor exactly should match the `stack:<name>` prefix up to ` by `; older log lines keep `stack:<name>`.
11. **Emergency stop:** `tn engine stack pause --all` and `resume --all` (`POST /api/stacks/pause-all`, `/resume-all`) pause and resume every stack with one confirm. `resume --all` resumes only what `pause --all` paused.
12. **`tn engine check`:** it now also scans process base classes and mixins outside the engine, and checks each use on `self.<requirement>` against that requirement alone, as at run time. It also warns about keys in `engine.toml` that nothing reads (`W014`), and checks the stack classes listed in `[engine] stacks`. Run it once: expect new `C013`, `C014` or `W011` for requirements on base classes, and a `C013` in a base method a process overrides even if that method no longer runs ([Checking a configuration](cli.md#checking-a-configuration)).
13. **Config schema:** `tn engine schema [-o FILE]` prints the JSON Schema of `engine.toml` for editors ([Configuration](configuration.md#sections)).

## From 0.1

1. **Gateway:** it moved to the SDK. Import `ProxySDK` from `tribulnation.sdk.gateway`, and upgrade the gateway and the manager together.
2. **Params:** declare them as `class Maker(Process[MakerParams])` and read them as `self.params`.
3. **Requirements:** `@Handle.require(Target, when=...)` replaces `self.require(...)`, `State[bool]` members replace `self.set_state(...)`, and the handle's `call`, `get` and `subscribe` replace `self.ipc`.
4. **Restart budgets:** a rolling limit is `RestartPolicy(limit=RestartLimit(max_restarts=N, within=T))`.
5. **API fields:** `args` is now `params` and `attempt_count` is now `attempt`. `TaskClient.start(process, id, params)` takes a mapping. `[[tasks]] args` in `engine.toml` is unchanged.
6. **Store:** an older database is migrated in place on first start. Back it up first; 0.1 can't open a migrated one.
7. **Commands:** use `tn engine ...`. Reinstall old service units with `tn engine service install`.

## Paused stacks

Older engines paused a stack without stopping its tasks, including when someone stopped one of its tasks by hand. Such a stack loads as `detached`, since its tasks may still be running. Resume or apply it to bring it back under the engine.

<!-- next -->

---

← [Python API](python.md) · **Next:** [Internals](../internals/index.md) →

<!-- /next -->
