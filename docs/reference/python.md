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

# Python API

## Running tasks in-process

`Runtime` runs processes as tasks in the current event loop, against any SDK implementation. It needs no gateway, manager or database:

```python
import asyncio

from tribulnation.engine import Runtime
from tribulnation.sdk.gateway import ProxySDK

from strategies.maker import Maker, MakerParams


async def main():
  async with ProxySDK.at('unix:///tmp/engine-gateway.sock') as sdk:
    async with Runtime(sdk, waiting_timeout=30, auto_stop_grace=30) as runtime:
      await runtime.start(Maker, 'btc', MakerParams(market='hl::BTC'))
      await runtime.wait()


asyncio.run(main())
```

`Runtime` has the same control methods as `self.tasks` (`start`, `stop`, `restart`, `get`, `list`), which take process classes, plus `register`, `wait` and `shutdown`. `start` registers the process and its requirements itself, and also accepts raw params as a mapping. Leaving the `async with` block stops every task, dependents first. Durable States keep their values in memory here, for the runtime's lifetime ([Durable States](../concepts/processes.md#durable-states)). `Coordinator` offers the same interface over worker processes.

## Controlling a running engine

```python
from tribulnation.engine import TradingEngine

async with TradingEngine.at(
  'unix:///tmp/engine-gateway.sock', api_url='http://localhost:3121'
) as engine:
  market = await engine.sdk.market('hl::BTC')
  await engine.task.start('maker', 'btc', {'market': 'hl::BTC'})
  await engine.task.stop('maker', 'btc')
```

`engine.sdk` is a gateway client, and `engine.task` a `TaskClient` over the [HTTP API](http-api.md). It names processes by string and has `list`, `get`, `start(process, id, params)`, `restart(process, id, params=None)` and `stop(process, id, purge=False)`. Its actions are attributed to `actor`, `api` by default.

`engine.stacks`, or `StackClient(url, HttpClient(), actor=...)` with `HttpClient` from `typed_core`, plans and applies [stacks](../concepts/stacks.md):

```python
plan = await engine.stacks.plan('btc', kind='pair', params={'market': 'btc'}, owner='desk')
print(plan.plan.steps, plan.plan.warnings)
result = await engine.stacks.apply(plan)
```

- `plan(name, *, kind=None, params=None, tasks=None, owner=None, labels=None, description=None)` returns a `StackPlan`: the request and the engine's `Plan` (token, steps, errors, warnings). Pass `kind` and `params` for a class stack, or `tasks`.
- `apply(plan)` sends the same request with the plan's token. A blocked plan raises `PlanConflict` before sending; a plan that changed meanwhile raises it with the new plan.
- `kinds()` lists the registered stack kinds with their params schema; it raises `ClassStacksUnsupported` if the engine has no `/api/stack-kinds` (older than 0.13.0).
- `pause_all()` and `resume_all()` plan the emergency stop and its undo (one plan per stack, and a token). `apply_all(batch)` carries it out and returns each stack's result; a batch that changed meanwhile raises `BatchConflict` with the new one.
- `put(spec, confirm=None)`, `pause`, `resume` and `delete` plan without `confirm` and act with the token; `put` sends a spec with a `kind` as its kind and params. `get`, `list` and `audit` read.

Before sending `kind` and `params`, the client checks the engine's OpenAPI schema and raises `ClassStacksUnsupported` if the engine predates stack classes (0.13.0) or the schema isn't JSON. Only a definite answer is remembered, so a failed schema request (an `httpx.HTTPStatusError`) is retried on the next call.

## The simulator in tests

`simulate(path)` from `tribulnation.engine.sim.harness` runs a config's processes and `[[tasks]]` on a bare `Runtime` over the simulated venue of its `[sim]` table, for pytest scenarios:

```python
from tribulnation.engine.sim.harness import simulate


async def test_quoter_quotes():
  async with simulate('engine.sim.toml') as run:
    await run.until(lambda: len(run.sim.resting('a:perp:BTC')) == 2)
    assert run.state('quoter', 'q1', 'quoting') is True
```

The run offers `until(condition)`, `status`, `state` (a task's State), `call` (an RPC, as a dependent would), `kill` (end an attempt without `shutdown()`, as SIGKILL would) and `stop_all`. An optional `overrides` function changes the loaded TOML first, for example to add a fault. `waiting_timeout` defaults to 10 s here. There is no manager and no metrics flusher, so metrics emitted in a test are never stored.

<!-- next -->

---

← [HTTP API](http-api.md) · **Next:** [Upgrading](upgrading.md) →

<!-- /next -->
