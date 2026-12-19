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

# Manager and Storage

The manager (`manager/`) turns every status change, log line and State update into a stored row and a live event, without making the runtime wait.

## Boot

`Manager.__aenter__` runs in this order:

1. Open `engine.db`, migrate it, mark active task rows `stopped`, close open attempts, and load the last start number of every task.
2. Enter the runtime (or the coordinator, with workers) and install the recorder's handlers.
3. Start the store writers, metrics and stacks.
4. Load `[engine] processes`, start the `[[tasks]]` from `engine.toml` as actor `config`, then start the re-apply of stacks in the background if that is enabled.

The HTTP server (and MCP) starts only after this, but doesn't wait for the re-apply: one venue that holds its stacks back can't keep the API, and with it the emergency stop, down. `GET /api/health` reports `reapply: running` until it ends. It takes the stacks' lock for each stack and decides there, from the stored state, whether a person changed the stack since it started (status no longer `applied` or `drifted`, another spec, `applied_at` after its start, or a task of it stopped, or started or restarted successfully, through `Manager`, `Stacks.touching`); those it skips. Only a confirmed `pause --all` ends it (`Stacks.stop_reapply`), before taking the lock; that, and shutdown, keep the stack it was applying as it was stored, so `pause --all` notes it like the others and the next start re-applies it. Without workers, the gateway client connects before the manager is built; with workers, only the workers connect.

## From the runtime to the screen

`Events` handlers are called synchronously inside whatever caused the event, so each one queues work and returns. One that raises is logged and skipped.

1. `Recorder.changed` numbers the change with its start and puts the task and attempt upserts on one unbounded queue, in order. A single writer commits them one at a time, so the stored status only moves forward.
2. It then calls `on_change`, which puts a `task_update` or `task_end` event on every websocket's bounded queue. A socket whose queue fills is closed.
3. `feed_socket` sends each queue in order. The dashboard upserts tasks by key.

Log lines reach the live feed at once. For storage they go on a bounded queue, and overflow is counted in `dropped_logs`; the writer stores a line `[daemon.logs] batch_interval` (5 s) after it was logged, with every line queued since, in one commit. A stop and the API reads that return stored logs or log counts write the queue first. A crash loses up to that interval of stored lines. States are never stored: `StateFeed` publishes the latest value of each, throttled, only while someone listens.

## engine.db

`engine.db` (`[daemon] db`) is SQLite in WAL mode. It holds the latest snapshot of every task, one row per attempt, the logs, and the stacks with their audit log. The schema version lives in `PRAGMA user_version`, and `manager/schema.py` migrates it in place. Metrics go to `<db stem>.metrics.db` next to it.

Both files use WAL with `synchronous=NORMAL`: a commit doesn't wait for the disk, so a manager crash loses nothing, and an OS crash or power loss can drop the last commits but never corrupts either file. A commit checkpoints the WAL into the database once it holds 16,000 pages (about 64 MB), and the WAL file is cut back to 128 MB after a checkpoint restarts it. Each file has one connection, so the engine's own reads never hold a checkpoint back; an outside reader that keeps a transaction open (a `sqlite3` shell, a backup) makes the WAL grow until it ends.

Resetting active rows on open makes a crashed manager read as a stop in the history.

`(process, id, start, attempt)` names one attempt for good, across restarts of the task and of the manager. Purging a task deletes its rows, but a running manager keeps counting starts from where it was.

## Shutdown

Tasks stop while the gateway can still reach the venues:

1. Children of `tn engine start` run in their own process groups, so a signal reaches only the launcher. It sends SIGTERM to the manager; a second signal kills both children.
2. The manager's server (`Server.capture_signals`) ends without raising the signal again, so the manager's context unwinds.
3. Stacks close first, so shutdown neither detaches nor drifts them. Every task then stops with reason `shutdown`, dependents first. The recorder drains its queues and the store closes last.
4. If a run ignored every cancellation, `exit_if_stuck` logs the stuck keys and exits. Workers do the same.
5. The launcher waits until the manager exited and its output pipe closed (workers inherit it), then stops the gateway.

<!-- next -->

---

← [How a Task Runs](task-lifecycle.md) · **Next:** [Workers and the Wire](workers.md) →

<!-- /next -->
