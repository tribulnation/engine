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

# Processes

A process is a Python class that the engine runs as tasks. Each task is one keyed instance of the class, and each run of a task is an attempt with a fresh instance.

The [tutorial](../tutorial/index.md) builds one step by step. This page holds the rules.

```python
from dataclasses import dataclass

from tribulnation.engine import BaseParams, Process, StopReason, State, Stream


@dataclass(frozen=True)
class Fill:
  size: float
  price: float


class HedgerParams(BaseParams):
  market: str = 'hl::BTC'


class Hedger(Process[HedgerParams]):
  connected = State[bool](False)
  position = State[float](0.0)
  fills = Stream[Fill]()

  async def run(self):
    market = await self.sdk.market(self.params.market)
    async with market.depth_stream(queue_size=1, overflow='latest') as books:
      self.connected.set(True)
      async for book in books:
        ...

  @Process.rpc
  async def hedge(self, size: float) -> float:
    ...  # place the order, then publish the fill
    self.position.set(self.position() + size)
    return self.position()

  async def shutdown(self, reason: StopReason):
    self.log.info('stopping: %s', reason)
```

## Params and name

Params are a pydantic model subclassing `BaseParams`, given as `Process[HedgerParams]` (or `Process[BaseParams]` for none), read as `self.params` and fixed for the life of a task. The tutorial's [Params](../tutorial/params.md) step writes a model and shows the start form it becomes.

Raw params, from the CLI, the HTTP API, `engine.toml` or a stack, are validated with unknown keys refused. A model instance built in Python is passed through as is; set `model_config = ConfigDict(extra='forbid')` to refuse unknown keywords there too.

The name defaults to the lowercased class name (`hedger`); override it with `class Maker(Process[MakerParams], name='dydx-maker')`.

## Run and shutdown

Instances are built with no constructor arguments. The runtime sets `self.sdk`, `self.log` and `self.params`, then calls `__init__()`, so a process may be a plain class or a dataclass whose fields all have defaults. Requirements don't hold during `__init__`; work that needs them belongs in `run()` or `setup()`.

`run()` is one attempt and takes no arguments. Returning ends the attempt with reason `requested`.

`shutdown(reason)` runs after every attempt that reached `run()`, unless its `setup()` raised or was cancelled ([Loops and handlers](#loops-and-handlers)), before any restart, shielded from cancellation and bounded by `shutdown_timeout` (10 s, a class attribute). Cancel resting orders here, not in a `finally` in `run()`, which a stop can cut short. The tutorial's [Restarts and `shutdown()`](../tutorial/restarts.md) step does both, and [Supervision](supervision.md#cleanup) has the rules.

## Members

Members are class attributes:

| Member | Declared as | What it is |
| --- | --- | --- |
| State | `State[T](default)` | A current value: read `self.x()`, write `self.x.set(v)` |
| Derived | `@Process.derived` | A value computed from States, recomputed when they change |
| Stream | `Stream[T]()` | Discrete events: `self.x.publish(event)`, no replay |
| RPC | `@Process.rpc` | A method other tasks can call, 5 s deadline by default |
| Requirement | `@Handle.require`, `@Handle.require_all` | A handle to another task ([Requirements](requirements.md)) |
| Loop | `@Process.loop` | A body run on start, on wake and on a timer |
| Handler | `@Process.on` | A body run per event or value of a requirement |
| Metric | `Counter`, `Gauge`, `Histogram` | A recorded series ([Metrics](metrics.md)) |

Other tasks reach a process only through these members, by declaring a requirement. The runtime also injects `self.sdk` (the SDK's market interface, backed by the gateway), `self.log`, `self.tasks`, `self.params` and `self.id`.

States and Derived values show live in the dashboard unless declared with `ui=False`; a Stream's events leave the process (dashboard, `/api/streams`) only with `Stream[T](ui=True)`.

Setting a State to an equal `bool`, number, `str`, `bytes`, `Decimal` or `None` is a no-op: nothing is updated, recomputed or notified, and `updated_at` keeps the time of the last change. A Derived recompute always counts as an update. Events and State defaults are shared objects; treat them as immutable.

Members are collected along the MRO, base classes first. A subclass replaces a member by redeclaring it as a member, for example another `@Process.loop`; setting it to `None` removes it. A plain method of the same name does not replace it: the inherited member keeps running with its original body.

The class statement checks the declarations and raises on the first mistake, naming the member: a requirement's `calls`, `reads` and `when` must name members of the target with the right kind, loops and handlers must be `async def` with the right signature, a class with loops or handlers must not override `run()`, and a durable State must declare its type, `State[T](...)`. `tn engine check` finds more, without running anything: see [Checking a configuration](../reference/cli.md#checking-a-configuration).

### Durable States

A State starts every attempt at its default. Declared with `durable=True`, it keeps its value instead:

```python
spent = State[Decimal](Decimal(0), durable=True)
```

Under `tn engine run`, each change is queued and written to `engine.db` in order by a separate thread, so `set()` never stalls the event loop; every later attempt starts from the stored value: after an error, an engine restart, or a re-apply with new params. A stored value that no longer validates against the type, say after the type changed, is dropped with a warning in the task log, and the State starts at its default. To reset a durable State, stop the task with purge (`DELETE /api/task/{process}/{id}?purge=true`, [HTTP API](../reference/http-api.md#routes)), which deletes its stored values with its history, and start it again. The type must be JSON-serializable.

A crash of the engine process loses the writes still queued (normally well under a millisecond's worth, longer while the database is busy, such as during log pruning); an OS crash or power loss can also lose the last stored ones, as the engine doesn't sync to disk on every `set()`. A write that fails, say on a full disk or a lock held for over a minute, is dropped with an error in the engine log, not the task log. A run abandoned for ignoring its cancellation stores nothing more: its later `set()` calls only change the value in memory. Durable States are for slow-changing values (amounts, counters, per-fill updates), not per-tick values. In the simulator durable States live in memory for one simulation run; in a `Runtime` run in-process ([Python API](../reference/python.md#running-tasks-in-process)) they live in memory for the runtime's lifetime.

## Loops and handlers

Instead of writing `run()`, a process can declare loops and handlers and let the default `run()` drive them. A process has one or the other, never both. The tutorial introduces loops in [First process](../tutorial/first-process.md) and handlers in [Requirements](../tutorial/requirements.md), and writes a `run()` by hand in [Full control: `run()`](../tutorial/run.md); this is the full form:

```python
class Quoter(Process[QuoterParams]):
  @Handle.require(Book, when=Book.live, reads=(Book.mid, Book.trades))
  def book(self) -> str:
    return self.params.market

  async def setup(self):
    ...

  @Process.loop(every=1.0, wake_on=(Book.mid,))
  async def quote(self):
    mid = self.book.get(Book.mid)
    ...

  @Process.on(book, Book.trades)
  async def on_trade(self, trade: Trade):
    self.quote.wake()
```

- `setup()` runs first, inside the attempt; then loops and handlers run together in one asyncio `TaskGroup`. A process with its own `run()` gets no `setup()` call.
- If `setup()` raises or is cancelled, the attempt ends without `shutdown()`. So `setup()` must not place orders or create anything that needs undoing; it reads and prepares, and may cancel what an earlier attempt left. Cleanup belongs in `shutdown()`, which may assume everything `setup()` set exists.
- A loop runs once at the start, then whenever it is woken: by `self.quote.wake()`, by an update of a `wake_on` value, or by its timer (`every`, counted from the end of a run). Wakes during a run collapse into one next run and runs never overlap, so a body should read current values rather than count wakes.
- A handler on a State gets the current value, then the latest after each update. A handler on a Stream gets every event in order, through an inbox of 1000 events by default (`queue_size`, `overflow`).
- The first loop or handler that raises ends the attempt.
- A class with no loops, no handlers and no `run()` fails when started, with `NotImplementedError`.

## Control plane

`self.tasks` starts, stops and inspects other tasks. Its actions are attributed to the calling task's key, such as `quoter/eth`, in the logs and the dashboard:

```python
await self.tasks.start(Maker, 'eth', MakerParams(market='hl::ETH'))
await self.tasks.restart(Maker, 'eth')  # current params, or pass new ones
await self.tasks.stop(Maker, 'eth')     # dependents first
info = self.tasks.get(Maker, 'eth')     # TaskInfo or None
everything = self.tasks.list()
```

`get` and `list` return status snapshots; they give no access to the task's members.

## Logging

Records logged inside a task go to its log, tagged with the attempt, and stream to the dashboard. Use `self.log`; the runtime sets it to `INFO`. Other loggers keep their own levels, set with `[logging]` in `engine.toml` (see [Configuration](../reference/configuration.md#logging)).

## Details

- `MarketId` (`<account>:<exchange>:<market>`, such as `hl::BTC`), `AccountId`, `ExchangeId` and `MarketSpec` (a market with its contract multiplier) are plain strings or models at runtime; in the start form they get a list to pick from, built from the market catalogue (under `tn engine sim`, from the simulator's markets too; see [Rehearsing on the simulator](../reference/cli.md#rehearsing-on-the-simulator)).
- `AssetId` (a catalogue asset ID, such as `bitcoin`) is a plain string too, checked for its shape only (lowercase letters, digits, `-` and `_`), so an uncatalogued ID like the sim's `btc` passes. The form searches the catalogue's assets for it by name or symbol, and its market lists then have that asset's markets first. A stack kind whose params have an `AssetId` at the top level names a new stack after it until a name is typed.
- In the start form, a `Decimal` is typed as text and sent as a string, so it keeps its digits; a `dict` is typed as JSON and a list of plain values with commas; a nested model is a table of its own, and a list of models a table with a column per item. A union of models told apart by a `Literal` field (`Field(discriminator='process')`, or a constant shared by every model) gets a cell for that tag, then the picked model's cells; switching keeps the fields the models share, and the tag is always sent.
- Overriding `task_id()` fixes a task's id from its params; a start under another id raises `TaskIdMismatch`.
- `Annotated[str, TaskOf(Hedger)]` marks a params field as the id of a `hedger` task: a plain `str` at runtime, checked by `tn engine check` against the configured tasks.
- `Annotated[Decimal, Unit('bps')]` names a params field's unit in its JSON schema, for the dashboard to show by the value. `Unit(quote='market')` is the quote currency of the market in the `MarketId` field `market`. `Unit('%')` is for a fraction: `0.5` is shown and typed as 50%. The value itself never changes: it is stored and sent as before, also in `engine.toml` and the API. Where a [metric unit](metrics.md) fits, use its name (`bps`, `s`, `bytes`).
- Frozen dataclass processes don't work yet.

<!-- next -->

---

← [Concepts](index.md) · **Next:** [Requirements and Handles](requirements.md) →

<!-- /next -->
