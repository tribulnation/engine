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

# Requirements and Handles

A process uses another task's RPCs, States and Streams only through a requirement it declares, so all traffic between tasks shows up in the declared graph. The tutorial's [Requirements](../tutorial/requirements.md) step declares a first one and shows the graph. Here a Maker needs a Hedger that is connected to its venue.

```python
from tribulnation.engine import BaseParams, Handle, Process

from .hedger import Hedger  # the Hedger from Processes


class MakerParams(BaseParams):
  market: str
  hedger: str = 'btc'


class Maker(Process[MakerParams]):
  @Handle.require(Hedger, when=Hedger.connected)
  def hedger(self) -> str:
    return self.params.hedger

  async def run(self):
    position = self.hedger.get(Hedger.position, max_age=60)
    new_position = await self.hedger.call(Hedger.hedge, 0.1)
    async with self.hedger.subscribe(Hedger.fills, queue_size=100, overflow='latest') as fills:
      async for fill in fills:
        self.log.info('hedged %s @ %s', fill.size, fill.price)
```

## Declaring a requirement

`@Handle.require(Target, when=...)` decorates a *key function* that returns the target's id, or the id and the params to auto-start it with: `return self.params.hedger, HedgerParams(market=self.params.market)`. It runs before any attempt exists, so it may read only `self.params` and `self.id`.

`when` is optional. It takes a boolean `State` or `Derived` value of the target (`Hedger.connected`), or a synchronous, side-effect-free predicate `Handle[Hedger] -> bool`. A predicate that raises or returns anything but a real `bool` counts as not holding, and is logged. Requirement cycles are refused at registration (`DependencyCycle`).

A handle gives use, not control: it can call, read and subscribe, never write or stop. Starting and stopping live on `self.tasks`.

### Declared uses

`calls` and `reads` list what the dependent uses: `@Handle.require(Hedger, calls=(Hedger.hedge,), reads=(Hedger.position, Hedger.fills))`. With either given, the handle admits only what was declared, each side checked on its own; an undeclared use raises `UndeclaredUse`, which under the default `run()` ends the attempt even if caught. Type checking doesn't narrow handles, but `tn engine check` finds undeclared uses in the source (see [Checking a configuration](../reference/cli.md#checking-a-configuration)).

### Requirements on a set of tasks

`@Handle.require_all(Target, when=..., optional=...)` takes a key function that returns a set of ids, started with defaults (`return set(self.params.hedges)`), or a mapping from id to auto-start params (`return {m: BookParams(market=m) for m in self.params.hedges}`). Each id becomes a requirement of its own, bound and lost on its own. The attribute is a read-only mapping from id to handle; an empty result requires nothing.

## What "holds" means

A requirement holds while the target task is `running`, still in the attempt the handle was bound to, and `when` is true. Nothing polls: a `set()` that changes a value re-evaluates the requirements on it before it returns. A `when` that goes false ends a hard dependent's attempt even if it is true again a moment later, since a flicker the Maker never saw could still have left fills unhedged.

A handle's `status` can't be watched or used as `when`, so readiness has to be a State the target sets.

## Optional requirements

`optional=True` makes a requirement that is planned and auto-started like any other, but the dependent doesn't wait for it and its loss never stops the dependent. The handle follows the target's key, rebinding to whichever attempt runs. While the target doesn't hold, `handle.available` is false and uses raise `Unavailable`; check one or catch the other at each use.

When an optional target is lost, a call in flight is cancelled and the caller gets `Unavailable`; a `watch` waits, then yields the new attempt's value; a subscription fails with `Unavailable`, so subscribe again.

An optional target that can't be auto-started is skipped, and its handle reports `stopped`. An explicit stop of the target doesn't cascade to optional requirers: they keep running, and each one's next attempt auto-starts the target again.

## When a requirement is lost

A hard requirement is bound to one attempt of the target and never switches, so even a quick restart of the target ends a hard dependent's attempt. When it stops holding, its calls in flight are cancelled, its subscriptions and watches fail with `Unavailable` (after any buffered events), and the dependent's run is cancelled with reason `dependency`. A hard handle used from `shutdown()` after the loss raises `Unavailable`.

After `shutdown('dependency')`, a fresh attempt with the same params starts at once and waits for its requirements again, even if the cancelled run raised on its way out. This recovery is outside the [restart policy](supervision.md#restart-policy) and spends none of its budget, so a Maker with the default `on='never'` still comes back once its Hedger does. If the dependency stays down past the 30 s waiting timeout, the wait fails and the policy decides.

![A crash seen from both sides. The Hedger's attempt 1 raises: the Maker's attempt 1 is cancelled with reason dependency and runs shutdown('dependency'), while the Hedger runs shutdown('error'). The Maker's attempt 2 starts at once and waits. After its restart delay the Hedger's attempt 2 runs and sets connected; the Maker's requirement holds and its attempt 2 runs.](media/recovery.svg)

## Using a handle

- **`await handle.call(Target.rpc, *args)`** runs the RPC within its deadline (5 s unless the RPC declares another) and raises `TimeoutError` past it; `Target.rpc.with_timeout(10)` changes it for one call. Calls run concurrently and are never retried.
- **`handle.get(Target.state, max_age=None)`** reads the current value synchronously, and raises `Stale` if it last *changed* more than `max_age` seconds ago. Setting an equal scalar doesn't refresh the age, so a heartbeat should publish a counter or a timestamp. A Derived value is as old as the oldest State it read, so `max_age` on it requires every input to be fresh.
- **`handle.watch(Target.state)`** yields the current value, then the latest after each update; a slow consumer skips to the newest.
- **`handle.subscribe(Target.stream, queue_size=1000, overflow='fail')`** yields every event in order from a bounded inbox of its own, so publishing never blocks. With `'fail'`, a subscriber more than `queue_size` behind gets `Overflow` after its buffered events; with `'latest'`, the oldest queued event makes room. Subscriptions end when the target leaves `running`, so dependents never see what its `shutdown()` publishes.
- **`handle.id`, `handle.status`, `handle.available`, `handle.optional`** describe the target and the requirement.

For a hand-written `run()`, `async for _ in wake_on((self.books, Book.price), every=1)` yields at once, then after any update of those States or after `every` seconds without one. Updates during the body collapse into one wake-up, so recompute from `get`.

## Auto-start and auto-stop

Starting a task starts the required tasks that aren't active, deepest first, with the params the requirements ask for, or with defaults if those validate; otherwise the start fails with `UnmetDependency`, naming every missing task. Asking for other params than an active task has, or two requirements asking for one key with different params, fails with `ParamsConflict`.

Every attempt plans again, so a required task that ended, for example past its restart budget, is started again by its dependents. Auto-started tasks are stopped after a grace period once nothing needs them: see [Supervision](supervision.md#auto-stop).

## Colocation

`colocate=True`, on `require` or `require_all`, runs the target on the dependent's [worker](workers.md#placement), for partners on each other's hot path. Without workers it has no effect.

<!-- next -->

---

← [Processes](processes.md) · **Next:** [Supervision](supervision.md) →

<!-- /next -->
