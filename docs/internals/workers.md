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

# Workers and the Wire

With `[daemon] workers` above zero, the manager runs a `Coordinator` behind the same interface as `Runtime`. It runs no task and opens no gateway client. Each worker says `hello` with its index, incarnation and engine version; another version is refused, since pickles only agree when both ends run the same code.

## Starting across workers

`Coordinator.start` calls `launch` (`workers/starting.py`): the checks and plan of `Runtime.launch`, plus placement, then `spawn` sends each new task to its worker. The coordinator plans and creates records without yielding, so two concurrent starts can't both plan one key. On a worker, `self.tasks` is `RemoteTasks`, which sends starts, stops and restarts to the coordinator.

Placement follows [Gateway and Workers](../concepts/workers.md#placement).

## Replicas

A requirement on another worker's task binds to a local replica `Task`. `Replicas.sync`, run whenever local tasks or the directory change, follows exactly the keys local tasks require that other workers run, sending `watch` with a fresh token. The serving worker answers with a snapshot, then sends every status change, attempt and cell update of the key, in order and unconflated. A replica ignores everything until the snapshot carrying its own token, since messages for an earlier watch of the key may still arrive; only `lost` applies at any time.

The directory comes from the coordinator and a key's updates from the worker that runs it, over different connections, so either can be ahead. A watch follows its key across tasks, a `status` with attempt `0` marking a new one, so a replica may already follow a restarted key over its old watch when the broadcast that the old task stopped drops it; the key is then followed again. Its dependents see it lost and back once more.

Cells keep their original update times on the shared monotonic clock, so `max_age` works on a replica as locally.

## Stops and loss

Only the coordinator cascades and auto-stops. `Coordinator.stop` runs the runtime's layered cascade, but each stop is a request to the task's worker, and it waits until that worker reports the task finished.

When a worker's connection closes, `Pool.disconnected` kills its process if it still runs. Once the process has exited, `Coordinator.lost` ends its active tasks as `error` with `ConnectionLost`, frees the keys they blocked and relaunches the worker; its explicit tasks are not restarted. There is no heartbeat and no request timeout, so a wedged worker whose process and connection are alive keeps its slot. A worker that loses the coordinator stops its tasks with cleanup and exits.

## The wire

Every connection is a Unix socket carrying frames: a 4-byte big-endian length, then a pickled tuple (protocol 5) whose first item names the message. There is no schema; a frame that won't decode closes the connection. A request is `('req', id, op, *args)`, answered by `('rep', id, ok, value)`. Each module that speaks the protocol lists its messages in its docstring.

Control and dashboard data go through the coordinator. Replication, RPCs and Stream subscriptions go directly between workers, over one connection per pair. A remote subscriber with more than 64 MiB queued unsent fails with `Overflow`. Workers forward each State's latest value at most every 0.1 s, and `ui` Stream events up to a bound, beyond which they are dropped and counted.

<!-- next -->

---

← [Manager and Storage](manager.md) · **Next:** [Module Map](modules.md) →

<!-- /next -->
