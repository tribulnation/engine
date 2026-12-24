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

## From 0.16.1

The built-in strategies move with 0.17.0: tribulnation-strategies 0.5.0 requires engine 0.17, and the engine's `strategies` extra requires strategies 0.5, which changes how `hedged-taker` and `hedged-maker` hedge (see Changed); their params are unchanged. On its first start the engine adds two indexes to `engine.db`; rolling back is safe, since an older engine ignores them.

New:

1. **Units of params:** `Annotated[Decimal, Unit('bps')]` names a params field's unit in its JSON schema. Values are stored and sent as before ([Processes](../concepts/processes.md#details)). The dashboard does not show units yet. The built-in strategies' params name theirs from tribulnation-strategies 0.5.0.
2. **One audit list:** `GET /api/audit` answers every stack's and every task's audit entries together, newest first, with the `read` scope; it is also the MCP tool `list_audit` ([HTTP API](http-api.md)).

Changed:

1. **The hedger follows the venues' positions:** in tribulnation-strategies 0.5.0, `hedged-taker` and `hedged-maker` trade on `hedge` whatever leaves the positions on `market` and `hedge` unmatched, read from both venues at start, after every fill and every 10 seconds. They used to add up their fills. Positions other than what the fills add up to are acted on only once they read the same for about 11 seconds, so one that lags a hedge does not get it hedged twice. `hedged-maker`'s quote is cancelled as soon as the positions are unmatched; it used to be cancelled on the next book of `hedge` ([Hedged taker](../strategies/hedged_taker.md#hedging)).
2. **A hedge of unclear outcome is sent again:** a rate-limited order counts as not placed, like a rejected one. After any other placement error, no answer within 10 seconds or a fill the venue did not report, the positions are read again as in point 1, and what is still unmatched is hedged. An unknown fill no longer pauses the task until restarted. A hedge that lands after that is hedged twice for a while; it shows in the positions and is traded back. A task does not stop itself at `max_notional` within a minute of such an order.
3. **Failed streams and calls no longer restart the task:** the quote is cancelled and the task tries again after 5 seconds, with the hedger running meanwhile. It restarts only if that cancel fails too.
4. **A stop logs a mismatch under the minimum as info:** when a task stops with the two positions apart by less than `hedge`'s minimum order size, it logs info. It used to log an error unless the task had stopped itself at the cap.

## From 0.16.0

Upgrading to 0.16.1 needs no database change. The engine's `strategies` extra now requires tribulnation-strategies 0.4, which changes how `hedged-taker` and `hedged-maker` behave (see Changed); their params are unchanged. tribulnation-strategies 0.4.0 requires engine 0.16.1.

Changed:

1. **Hedged strategies stop at the cap:** in tribulnation-strategies 0.4.0, a `hedged-taker` or `hedged-maker` task stops itself, as `stopped`, once its position is at `max_notional` and every fill is hedged; the maker's quote is cancelled by the stop. It used to keep running with nothing to do. Its stack shows it as drift (`drifted`); a re-apply, a resume or an engine start with the task in a stack or `[[tasks]]` entry starts it again, and it stops again at once ([Hedged taker](../strategies/hedged_taker.md#how-it-behaves)).
2. **The last order takes the remainder:** when what is left of `max_notional` after an order of `order_notional` would be under the market's minimum order, that order takes all of it, so the position reaches `max_notional` instead of stopping one small order short.
3. **`edge_bps` is net of fees:** both strategies read the account's fee rates from both venues when a task starts and clear `edge_bps` after them: the maker after its maker fee on `market` and the taker fee on `hedge`, the taker after the taker fees on both. It used to be gross. To trade at the same prices as before, lower `edge_bps` by those fees; on a market whose venue can't read account fees, the task fails at start and retries every 5 seconds ([Hedged maker](../strategies/hedged_maker.md#params)).
4. **A task stopping itself doesn't detach its stack:** the engine counts it as drift, like any stopped task, not as a takeover. A stack whose task stopped itself used to become `detached`.

## From 0.15.1

Upgrading to 0.16.0 moves the built-in strategies with it: tribulnation-strategies 0.3.0 requires engine 0.16, and the engine's `strategies` extra requires strategies 0.3. If you run `hedged-taker`, `hedged-maker` or `dca`, rename their params as you upgrade (see Changed). On its first start the engine adds a `task_state` table to `engine.db`; rolling back is safe, since an older engine ignores it.

New:

1. **Durable States:** `State[T](default, durable=True)` keeps its value across attempts and engine restarts, in `engine.db`, until the task is purged ([Processes](../concepts/processes.md#durable-states)).

Changed:

1. **DCA `spent` is durable:** the built-in `dca` strategy keeps `spent` across restarts of the task and of the engine, so `total_notional` counts every buy until the task is purged; it used to count from zero after a restart ([DCA](../strategies/dca.md)).
2. **Strategy params name their unit:** in tribulnation-strategies 0.3.0 a param's unit is the suffix of its name. `hedged-taker` and `hedged-maker` rename `size` to `max_notional`, `slice` to `order_notional`, and `slippage` (a fraction, default `0.005`) to `slippage_bps` (basis points, default `50`); `dca` renames `notional` to `order_notional`. Notionals are in the market's quote currency. Each version accepts only its own names, so rename in this order: stop or pause the `hedged-taker`, `hedged-maker` and `dca` tasks and the stacks that run them, upgrade, then start the tasks or re-apply the stacks and `engine.toml` `[[tasks]]` args with the new names, with `slippage` multiplied by 10000. A stack stored with the old names fails when it is re-applied on 0.16, on start or on resume ([Hedged taker](../strategies/hedged_taker.md#params), [DCA](../strategies/dca.md#params)).

## From 0.15.0

Upgrading to 0.15.1 needs no database change.

New:

1. **EVEDEX browser login:** an EVEDEX account with `login = "browser"` and a `session_file` signs in through the SDK gateway's wallet-login listener, set in `[auth.browser]`; the owner key stays in the wallet. Accounts with `private_key` are unchanged ([Configuration](configuration.md#evedex-wallet-login)).

Changed:

1. **The sim keeps its own database:** `tn engine sim` stores its tasks, logs and metrics in `<config stem>.sim.db` beside its config (`engine.sim.db` for `engine.sim.toml` or `engine.toml`) and ignores `[daemon] db`, so it never writes into a live manager's `engine.db`. A previous sim run's tasks and logs in the old file are not carried over ([CLI](cli.md#rehearsing-on-the-simulator)).

## From 0.14.3

Upgrading to 0.15.0 needs tribulnation-sdk 5 and the 5.0 releases of the venue packages you use, installed together (`pip install -U tribulnation-engine` pulls in the SDK and its dydx and hyperliquid packages; upgrade any other venue package in the same command). The built-in strategies move with it: tribulnation-strategies 0.2.0 requires engine 0.15, and the engine's `strategies` extra requires strategies 0.2. No database change.

Changed:

1. **No `shutdown()` after a failed `setup()`:** for a process with loops or handlers, an attempt whose `setup()` raises or is cancelled now ends without `shutdown()` (it used to run with whatever `setup()` had set). `setup()` must not place orders or create anything that needs undoing; cleanup belongs in `shutdown()`, which may assume everything `setup()` set exists. A process with its own `run()` is unchanged ([Processes](../concepts/processes.md#loops-and-handlers)).
2. **The API serves during the re-apply on start:** with `reapply_on_start`, stacks are re-applied in the background while the API already serves. A deploy that took the API coming up to mean "stacks re-applied" must now poll `GET /api/health` until `reapply` is not `running` ([Stacks](../concepts/stacks.md#engine-restarts)).
3. **SDK 5:** the engine requires `tribulnation-sdk>=5.0.0,<6` (was `>=4.6.0,<5`). `confirm=` is a parameter of every market's `place_order` and `place_orders`, and the SDK 4 confirm helpers (`confirms_orders`, `confirm_order`, `confirm_orders`, `placement_final`, `final_fill`, `CONFIRM_FIRST_POLL`, `CONFIRM_MAX_POLL`) are gone. A strategy that called `place_order(..., confirm=...)` needs no change; one that checked `confirms_orders()` drops the check, since a market that does not trade raises `NotImplementedError` from `place_order` with or without `confirm`. Sim markets confirm with the SDK's own read-back, so a `reports_fill = false` sim market now polls on the SDK schedule (first read after 100 ms, doubling up to 1 s) and logs each failed read.

Fixed:

1. **Restart with refused params:** a restart checks the new params before it stops the task, so params a start would refuse (HTTP 422 for params that don't validate or a key function that returns the wrong type, 409 for a `task_id()` mismatch, a params conflict or an unmet dependency) now leave a running task running with its old params; it used to stop it first.

## From 0.14.2

Upgrading to 0.14.3 needs nothing from you beyond an SDK at 4.6.0 or newer, which pip or uv pulls in with the engine.

New:

1. **Sim markets confirm orders:** `SimMarket.place_order` and `place_orders` take `confirm=` like a venue market, so a strategy that confirms its orders runs the same code in `simulate()` and live. An immediate order's fill is final at placement when the account `reports_fill`; with `reports_fill = false` the confirm reads it back with `query_order`, so `query_order` faults can leave the fill unknown at the deadline, as on a venue that answers before matching. Placement faults (ambiguous, reject, outage) still raise, and a partial fill confirms its fraction ([Python API](python.md#the-simulator-in-tests)).

Changed:

1. **SDK floor 4.6.0:** the engine requires `tribulnation-sdk>=4.6.0,<5` (was `>=4.3.0`), the first SDK with `confirm_order`. A gateway in its own environment needs SDK 4.6.0 or later only if a strategy passes `confirm=` through it ([Workers](../concepts/workers.md)).

## From 0.14.1

Upgrading to 0.14.2 needs nothing from you. On its first start the engine empties `<db stem>.metrics.db` once (metrics history starts again, with a warning in the log) adds a `task_audit` table to `engine.db` and drops its `task_logs` attempt index; task records and logs are kept.

**Rolling back to 0.14.1 or older:** stop the engine and delete `<db stem>.metrics.db` with its `-wal` and `-shm` files before starting the older release. An older release does start and keep recording on a 0.14.2 metrics file, but it rebuilds its old index there (about 1.5 s per 3.6M points at its first start), writes as much as before 0.14.2, and its prune scans the file once for each series left without points (about 0.2 s each, off the event loop). Deleting the file avoids all of that; only metrics history is lost. `engine.db` needs nothing: an older release ignores `task_audit` and rebuilds the `task_logs` attempt index at its first start.

New:

1. **Route scopes:** a proxy in front of the engine passes the scopes it verified in `X-TN-Scopes`, and a request with that header reaches only what its scopes cover (`read`, `trade`). `trade` includes the direct task controls (start, restart, stop without `purge`), and each of these is kept in the task's audit (`GET T/audit`). A request without the header reaches every route, as before ([HTTP API](http-api.md#scopes)).
2. **MCP:** with the `mcp` extra, the manager serves MCP at `/mcp`. Its tools are thin wrappers over the HTTP routes, and the same scopes apply ([HTTP API](http-api.md#mcp)).
3. **Restart jitter:** `RestartPolicy(jitter=...)` spreads each restart delay at random, so tasks that fail together restart apart ([Supervision](../concepts/supervision.md#restart-policy)).
4. **Loop stall lines:** the manager, the gateway and workers log one WARNING through `tribulnation.engine.diagnostics` when the event loop is held for more than 50 ms, with the stack that held it, at most one per 10 s ([Metrics](../concepts/metrics.md#diagnostics)).
5. **Dashboard:** States show Decimals in plain notation, and task params show durations as `5s` and leave unset params out.

Changed:

1. **Metrics are stored in time order:** about 60 times fewer disk writes from the metrics file. Reading one series now scans every series in the range: about 250 ms for 24 hours of 1 minute windows at 2,000 series, while charts of several series get faster ([Metrics](../concepts/metrics.md#storage)).
2. **Fewer disk writes from the stores:** `engine.db` and the metrics file checkpoint their WAL every 16,000 pages instead of 1,000, and `engine.db` now syncs like the metrics file (`synchronous=NORMAL`, no fsync per commit). Each `-wal` file now sits at up to about 128 MB; a larger one left by an older engine shrinks after its next checkpoint. A power loss or OS crash can drop the last commits (task updates, log lines) but doesn't corrupt either file; a manager crash loses nothing ([The Manager](../internals/manager.md#enginedb)).
3. **Task logs are stored in batches:** `[daemon.logs] batch_interval` defaults to 5 s (was 0.5), one commit per batch. The live feed still shows each line at once, and a stop or an API read of logs or log counts stores what is queued first, but a crash loses up to the last 5 s of stored lines. `engine.db` drops the `task_logs` attempt index, so reads filtered by attempt and the attempts' log counts walk the task's rows: about 0.05 to 0.1 s for a task with 70k rows.
4. **A full metrics store makes room:** at `max_series`, a new series first deletes the series with no row for 24 hours, instead of being refused until they expire, and refused rows are logged once per metric ([Metrics](../concepts/metrics.md#storage)).
5. **Idle tasks' lifecycle counters** (`task.restarts`, `task.errors`, `task.log_warnings`, `task.log_errors`) are written at start and then once a minute, not every 2 s; they still read 0.

Fixes:

1. **Plan tokens are keyed:** a stack plan's `confirm` token is now an HMAC with a secret the engine makes at start, not a plain hash of the plan, so anyone who could read a plan could no longer compute its token. A token made before an engine restart gets a `409` with the new plan; plan again and confirm that ([Stacks](../concepts/stacks.md)).
2. **Workers freeze the GC before tasks start:** a worker no longer freezes 60 s in, which kept a restarted task's old attempt in memory for good. `[daemon.gc] freeze_delay` now applies to the manager and the gateway only ([Metrics](../concepts/metrics.md#tuning-the-loop)).
3. **A stop goes through when its audit record fails:** the failure is logged; a start or restart is still refused ([HTTP API](http-api.md#scopes)).
4. **Smaller fixes:** a stream between workers that its publisher ended no longer stays in memory, and the diagnostics summary no longer recounts the frozen GC objects every minute.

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
