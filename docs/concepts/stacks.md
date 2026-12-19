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

# Stacks

A **stack** is a named group of tasks, with their params, that the engine keeps as declared. The engine checks what it knows itself: processes, params, requirements and which stack owns a task. Whether a stack makes sense for your strategy is for whatever writes it to check before applying. Tasks in no stack are **unmanaged**.

```json
{
  "name": "btc-basis",
  "owner": "research",
  "description": "BTC basis carry",
  "tasks": [
    {"process": "hedger", "id": "btc", "params": {"market": "hl::BTC"}},
    {"process": "maker", "id": "btc", "params": {"market": "hl::BTC"}}
  ]
}
```

Stack files may be JSON or TOML. A task belongs to at most one stack, and its params are stored normalized, defaults filled in. Keep one source of params per strategy: a stack or a process that manages tasks, not both.

## Stack classes

A **stack class** computes a stack's tasks from params, the way a process computes its work from its params. It subclasses `Stack`, parameterized with a pydantic params model, and names its `kind`. The manager loads the classes from `[engine] stacks`, next to `processes`; workers don't.

```python
class PairParams(BaseModel):
  market: str
  size: int = 1
  quote: bool = True

class Pair(Stack[PairParams], kind='pair'):
  """A hedger and, when quoting, a maker on one market."""

  def check(self) -> list[Finding]:
    if self.stack_name != self.params.market:
      return [Finding.error('name', 'name the stack after its market')]
    return []

  def tasks(self) -> list[DesiredTask]:
    market, size = self.params.market, self.params.size
    tasks = [DesiredTask(process='hedger', id=market, params={'market': market, 'size': size})]
    if self.params.quote:
      tasks.append(DesiredTask(process='maker', id=market, params={'market': market}))
    return tasks
```

```toml
[engine]
stacks = ["strategies.pair:Pair"]
```

A class stack is sent as `{"kind": "pair", "params": {"market": "btc"}}` instead of `tasks`. The engine stores the params as sent, and on every apply, resume and re-apply validates them (unknown keys are refused), builds the instance, and plans what `check()` and `tasks()` return. `check()` and `tasks()` read only `self.params` and `self.stack_name`: everything else is for the tasks to check at run time. `Stack.build(name, params)` does the same in tests.

- **Findings**: `check()` returns `Finding.error(...)`s, which block the plan, and `Finding.warning(...)`s, which don't; the plan shows them as `<kind>.<id>`. With an error, `tasks()` isn't called. An unregistered kind (`engine.unknown-kind`), params that don't validate (`engine.invalid-stack-params`, with each error's `loc`) and a class that raises (`engine.stack-failed`) block the plan too, which then stops nothing.
- **Stored tasks**: the stack keeps the tasks it last expanded to. Pause, delete and release use them and never load the class, so a stack whose class is gone can still be paused or deleted. A changed class re-expands on the next apply, resume or re-apply; a stack whose stored params no longer validate is `failed` on a re-apply at start.
- **Conversions**: a plain stack becomes a class stack by applying its kind and params; with a matching expansion every step is `unchanged`. Sending `tasks` for a class stack is an error (`engine.stack-kind-change`): to make it plain, delete it and create it again.

In the dashboard, **New stack** offers the engine's kinds next to plain tasks, and a class stack is edited through its kind's form instead of its tasks. The form is generated from the params model, nested models, lists of models and tagged unions of models (a picker for the tag, then that model's fields) included; a free `dict` is edited as JSON and a `Decimal` as text, so it keeps its digits. It sends only the fields that differ from their defaults, so the rest follow the class's defaults (a blank input of a nested model shows and takes the value in its field's default), and it marks each `engine.invalid-stack-params` error on the field at its `loc`. When the params have an `AssetId` at the top level (a hedge group's `asset`), picking the asset also names a new stack after it, as long as no name has been typed.

`tn engine stack check btc.toml` expands a class stack file offline, with `check()`'s findings, and `tn engine stack kinds` lists the engine's kinds ([CLI](../reference/cli.md#stacks)). From Python, `engine.stacks.plan(name, kind=..., params=...)` and `engine.stacks.apply(plan)` ([Python API](../reference/python.md#controlling-a-running-engine)).

## Plan and apply

Every write, from the dashboard, the CLI or HTTP, goes through one planner, and applying needs the plan's token, so what is applied is what was shown.

```bash
tn engine stack plan btc.toml       # show the plan; exit 1 if blocked
tn engine stack apply btc.toml      # plan, ask, apply exactly that plan
tn engine stack show btc-basis      # desired, status, drift, live tasks
```

Over HTTP, `PUT /api/stacks/{name}` returns the plan. With `?confirm=<token>` it plans again and applies if the token still matches and the plan has no errors; otherwise it answers `409` with the new plan. Error and warning messages are not part of the token, only their ids. The token is keyed with a secret the engine makes at start: seeing a plan is not enough to compute it, and a token from before a restart gets the new plan.

- **Steps**: `create`, `restart` (with the params `diff` and the tasks it `disrupts`), `stop` for a task that left the stack, and `unchanged`. An `unchanged` step marked `adopt` takes a running unmanaged task into the stack.
- **Order**: stops first, dependents before what they require, then creates and restarts in layers, requirements first.
- **Execute**: each start layer must reach `running` within `ready_timeout` (60 s). The first failing step ends the apply: what was done stays done, the rest is `skipped`, and the stack is `failed`. Applying again continues from what runs.

A plan has `errors`, which block it, and `warnings`, which don't; both have ids starting with `engine.`. Errors cover a task listed twice or owned by another stack, an unknown process, invalid params or id, a task still stopping, and a requirement that would get other params or can't be auto-started. Warnings cover a stop that cascades outside the plan, a requirement that will be auto-started, and one that belongs to another stack.

Control actions are attributed to `stack:<name> by <actor>`, with the actor of the apply, pause, resume or delete (`engine` for a re-apply at startup), so a task's log reads `stop st-maker/btc by stack:btc by ops`. Only an actor outside the stack can detach it. The audit log in `engine.db` records every apply, pause, resume, delete and detach with its actor, plan and step outcomes.

## Status and reconcile

![The seven stack statuses: confirmed writes go through applying or deleting; reconciles move between applied and drifted; takeovers detach.](media/stack-status.svg)

A reconcile loop compares every stack with what runs, on every status change and at least every `reconcile_interval` (5 s).

- **Drift** is what no restart policy will fix: a desired task that is `missing`, `stopped`, `failed` with no restart left, or running with other `params`. Waiting, restarting or stopping is not drift. The stack becomes `drifted`, and nothing is re-created until a resume or an apply.
- **Takeovers detach.** If anyone outside the stack stops one of its tasks, or starts or restarts one with other params, an `applied`, `drifted` or `paused` stack becomes `detached`, with a reason (`maker/btc stopped by api`) and an audit entry. The engine then leaves it alone instead of fighting the person, until a resume or an apply. Restart policies, auto-stops and same-params restarts are not takeovers.
- **Held statuses**: `failed` stays until a resume, an apply or a delete. `applying` and `deleting` have no automatic exit after a crash.
- **Delete** stops the stack's tasks, dependents first; `--release` leaves them running, unmanaged.

## Pause and resume

`tn engine stack pause NAME` plans stopping every active task of the stack, dependents first. While `paused`, an outside start or restart of one of its tasks detaches the stack. `tn engine stack resume NAME`, or an apply, starts what the pause stopped.

**The emergency stop** is `tn engine stack pause --all`: one plan over every stack that isn't paused, one confirm. A stack whose pause would stop another stack's tasks is paused after that one, so no stack is detached by another's pause. A stack whose plan is blocked when its turn comes, or that fails, is reported and the rest are paused anyway; one that fails part way is left `failed` with some tasks stopped, and must be resumed by hand. `tn engine stack resume --all` resumes the stacks that `pause --all` paused while they were `applied` or `drifted`, the last paused first; a `failed` or `detached` stack is paused but not resumed, and one paused, resumed or applied by hand since is left alone. Both re-plan each stack when its turn comes, and refuse the confirm only if the set of stacks changed since the plan was shown.

## Engine restarts

Tasks don't survive an engine restart; stacks do, and show as `drifted` (`missing`) until resumed. With `reapply_on_start = true` in `[daemon.stacks]`, every `applied` or `drifted` stack is re-applied at startup as actor `engine`, through the same planner. A stack whose plan has errors is `failed`, with the errors as its reason. The re-apply runs in the background: the API serves from the start, and `GET /api/health` shows `reapply: running` until it is `done` (every stack handled; check the stacks' statuses) or `failed` (a stack's re-apply raised: that stack is `failed` with the error as its reason). It goes stack by stack, under the same lock as every apply, so a stack pause, delete or apply during it waits for the stack being re-applied, then goes ahead, and the re-apply goes on. For the stack being re-applied itself, the confirm waits for that apply and is then refused with `409` and the new plan, since the apply changed it: plan again. It leaves alone every stack a person changed since it started: paused, deleted, applied, or one whose task a person started, restarted or stopped through the task API (a stop counts even when that task isn't running yet; a start or restart the engine refused doesn't count); such a change to the stack it is applying now waits for that apply, then lands. This covers the tasks a stack lists: a requirement it doesn't list, such as a shared feed, is auto-started again when a stack that needs it is re-applied, as on any apply. Only `pause --all` ends it (`reapply: stopped`), without waiting: the stack it was applying is kept as it was (`applied` or `drifted`), like the ones after it, so `pause --all` pauses them all and `resume --all` brings them all back. The re-apply ends once `pause --all` is confirmed; if a stack change queued just before it changes the batch, the pause is refused (409) but the re-apply has still ended, so plan `pause --all` again.

A `[[tasks]]` entry in `engine.toml` starts outside every stack, so it detaches a stack that lists the same task with other params. Requirements a stack doesn't list are auto-started and stay unmanaged.

<!-- next -->

---

← [Gateway and Workers](workers.md) · **Next:** [Metrics and Diagnostics](metrics.md) →

<!-- /next -->
