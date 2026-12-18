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

# Gateway and Workers

Each host runs one SDK gateway; tasks run in the manager or on worker processes. The [home page](../index.md) has a diagram of a host.

## The gateway

Tasks never hold venue connections. `self.sdk` is a client of the SDK gateway, the one process per host that owns every venue client and credential, since venue rate limits apply per account and per IP. The gateway and its protocol belong to the SDK.

`tn engine start` launches the gateway, then the manager. On Ctrl-C, SIGTERM or `tn engine stop` it stops the manager first, so every task's `shutdown()` can still reach the venues, then the gateway, giving each `--shutdown-timeout` seconds (default 15) before killing it. If the gateway exits, the launcher stops the manager too.

To use a gateway you run yourself, start only the manager against its socket:

```bash
tn gateway --config sdk.toml --socket /tmp/engine-gateway.sock    # the SDK's own command
tn engine manager --config engine.toml --socket /tmp/engine-gateway.sock
```

`tn engine gateway` runs the same gateway, configured from `engine.toml`. A manager never stops a gateway it didn't start; at startup it retries the connection for about 15 seconds, then exits with `GatewayUnavailable`.

The engine requires SDK `>=4.6.0,<5`, which speaks [gateway protocol](https://github.com/tribulnation/sdk/blob/main/docs/gateway-protocol.md) `tribulnation-gateway.v2`. A peer on another version is refused with `GatewayError`, so upgrade the gateway and the engine together.

## Venue calls

The engine doesn't retry, mask or resubmit venue calls; it only counts them in the `venue.*` [metrics](metrics.md#built-in-metrics). A broken connection doesn't prove that an order didn't execute, so after an unknown outcome or a restart, `run()` should ask the venue. Add retries with your own SDK Context middleware.

## Workers

By default every task shares the manager's event loop. With `[daemon] workers = N` in `engine.toml`, or `--workers N` on `tn engine start` and `tn engine manager`, tasks run on N worker processes, each with its own event loop:

```
tn engine start --workers 3
├── gateway
└── manager    coordinator: placement, control plane, API, store; runs no task
    ├── worker 0   tasks, with their own gateway connection
    ├── worker 1
    └── worker 2
```

The coordinator alone decides what starts where and what stops; each worker connects to the gateway itself. The API, the dashboard and `self.tasks` work the same either way.

### Placement

The coordinator places each task when it starts:

- **Colocated**: a task goes to the worker of the tasks it colocates with. `colocate=True` on a requirement joins the two tasks, in both directions and transitively.
- **Otherwise**: it goes to the worker with the fewest active tasks. Load is a task count, not CPU use.

A running task never moves on its own, except one that nothing requires, such as a feed started before its strategy: it is restarted on the group's worker. Joining unmovable tasks from different workers fails with `PlacementConflict` (HTTP 409).

### Across workers

A requirement on a task on another worker behaves as it would locally. The requirer's worker holds a replica of the target, with its status, States and Derived values copied in order on every update. `when`, `get` (including `max_age`), `watch` and dependency loss work unchanged, and reading a State costs no round trip.

RPCs and Stream subscriptions go directly to the target's worker. Each RPC costs a round trip between processes, so colocate frequent partners. Its deadline covers the whole trip, and cancelling the caller cancels it remotely.

### When a worker exits

A worker whose connection is lost is killed, and its tasks end as `error` with `ConnectionLost`; dependents on other workers recover once auto-started targets run again elsewhere. The worker is relaunched after 1, 2, 5, 10, 30, then 60 seconds for consecutive exits, but its explicitly started tasks are not restarted: a strategy whose process died mid-order is left to an operator. There is no heartbeat: a worker counts as lost only when its connection closes or its process exits. A worker that loses the coordinator stops its tasks, with cleanup, and exits.

### What to watch

Each worker's log lines are marked `w<N>`, and live task data from the API includes the task's `worker`. The `worker.rpc` metric is the round trip of RPCs to other workers, and `worker.replica` the delay of replicated State updates.

<!-- next -->

---

← [Supervision](supervision.md) · **Next:** [Stacks](stacks.md) →

<!-- /next -->
