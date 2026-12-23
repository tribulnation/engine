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

# CLI

The engine's commands live under `tn engine`; every one takes `--help`. Commands that read a configuration take `-c/--config` (default `engine.toml`; `engine.sim.toml` for `sim`). `start`, `manager` and `gateway` load `.env` from the config file's directory; `check`, `graph` and `sim` don't. The long-running ones take `-v`, repeated for debug output.

## Running the engine

| Command | Purpose |
| --- | --- |
| `tn engine init [DIR] [-f]` | Scaffold `engine.toml`, `.env` and an example strategy; with `tribulnation-engine[strategies]` installed, `engine.toml` also lists the [built-in strategies](../strategies/index.md) |
| `tn engine start [-d] [-w N] [--shutdown-timeout S]` | Run the gateway and the manager, and its workers, as child processes |
| `tn engine stop` | Stop an engine started with `-d` |
| `tn engine gateway [-s SOCKET]` | Run only the SDK gateway |
| `tn engine manager [-s SOCKET] [-w N]` | Run only the manager and its HTTP API, over a running gateway |
| `tn engine register TARGET` | Load process classes into a running manager |
| `tn engine stack ...` | Plan and apply [stacks](../concepts/stacks.md) |
| `tn engine service install` | Run `tn engine start` as a systemd user service |

`start -d` runs in the background, writing `.engine.pid` and `engine.log`; `stop` sends it SIGTERM, the same ordered shutdown as Ctrl-C ([Gateway and Workers](../concepts/workers.md#the-gateway)).

```bash
tn engine service install --cwd . --memory 2G --timeout-stop-sec 35 --shutdown-timeout 15
tn engine service status
tn engine service logs -f
```

The unit restarts the engine when it exits. `--timeout-stop-sec` must be greater than `--shutdown-timeout`, or `install` refuses. The launcher may wait the shutdown timeout twice, once per child, so give systemd more than twice the shutdown timeout. The defaults (20 and 15) don't meet this: pass `--timeout-stop-sec`, as above.

`tn engine dev profile` samples the CPU, memory, threads and open files of a running engine.

## Tasks

```bash
tn engine task start maker btc -p market=hl::BTC -p hedger=btc
tn engine task restart maker btc       # keeps the current params
tn engine task get maker btc
tn engine task list
tn engine task stop maker btc          # waits for cleanup
```

Params are repeated `-p key=value`, validated by the process's params model. `restart` with `-p` replaces the params. The commands talk to `http://localhost:3121` unless `-u` names another manager, and every action is recorded with the actor `cli`.

## Stacks

```bash
tn engine stack plan btc.toml            # show the plan; exit 1 if blocked
tn engine stack apply btc.toml           # plan, ask, apply exactly that plan
tn engine stack list                     # name, status, tasks, kind, drift
tn engine stack show btc                 # kind and params, tasks, status, drift, live tasks
tn engine stack audit btc
tn engine stack pause ./btc.toml         # a stack file, given as a path, names its stack too
tn engine stack resume btc
tn engine stack pause --all              # the emergency stop: every stack, one confirm
tn engine stack resume --all             # what pause --all paused
tn engine stack delete btc [--release]
tn engine stack kinds                    # the engine's stack kinds and their params
tn engine stack check btc.toml -c engine.toml
```

A stack file is TOML or JSON with `name`, `owner`, `labels`, `description`, and either `tasks` or a [stack class](../concepts/stacks.md#stack-classes)'s `kind` and `params`:

```toml
name = "btc"
kind = "pair"
owner = "desk"

[params]
market = "btc"
size = 2
```

`show`, `audit`, `pause`, `resume` and `delete` take a stack name or a stack file (`.toml`, `.json`) to read it from. Writes ask before applying unless `-y`, print JSON with `--json`, and are attributed to `--actor` (default `cli`); every command but `check` talks to `-u` (default `http://localhost:3121`).

`kinds` prints each kind's name, the first line of its docstring and its params, from the running engine. `check` runs nothing and needs no engine: it imports the config's `[engine] stacks`, validates the file's params, runs `check()` and `tasks()`, and prints the expanded tasks and the findings. It exits 1 on an error, an unknown kind or a target that doesn't import, and 2 if the file isn't a class stack or the config is missing. The tasks themselves are checked against the processes only when planned.

## Checking a configuration

`tn engine check` runs nothing. It imports `[engine] processes` and every process they require, and the `[engine] stacks` classes (an import error or two classes of one kind is a `C000`; their sources aren't scanned). It scans the processes' sources for undeclared uses (and the bodies of their base classes, against the requirements each configured process runs with, overrides included; the engine, the standard library and other installed packages are skipped, but a project installed as a wheel still has its own base classes scanned; a base method a process overrides is checked too, even if it no longer runs for that process, so a use in it can give a `C013`), and walks `[[tasks]]` in order the way the runtime plans starts, calling the real params models, key functions and `task_id()`.

It prints one line per finding and one `colocated:` line per colocation group, then `N processes, M tasks: ok` (or the error and warning counts). The exit code is 0 with no errors (warnings allowed), 1 with errors, and 2 if the config file is missing. Stack files are checked by the stack planner instead, and class stack files by [`tn engine stack check`](#stacks).

| Code | Finding | At run time |
| --- | --- | --- |
| `C000` | The processes or stack classes don't import, a stacks target isn't a `Stack` class, or two have one kind | The manager can't load them |
| `C001` | Args fail the params model or name no field | Validation error at start |
| `C002` | A `TaskOf` value names a task nothing starts | Nothing: it is a plain string |
| `C003` | A hard requirement's target can't be auto-started | `UnmetDependency` |
| `C004`, `C005` | A requirement wants other params than a configured or auto-started task has | `ParamsConflict` |
| `C006`, `C007` | An id differs from `task_id()` | `TaskIdMismatch` |
| `C008`, `C009` | A duplicate task, or one configured after something auto-starts it | `AlreadyRunning` |
| `C010` | One market with two multipliers across `MarketSpec` args | Sizes quietly differ |
| `C011` | No process of that name | The manager fails at boot |
| `C012` | A key function or `task_id()` raised or returned the wrong shape | The same error, at planning |
| `C013` | An undeclared call or read | `UndeclaredUse` ends the attempt |
| `C014` | A checked handle is bypassed | Nothing: the bypass works |
| `C015` | An `every` function raised or gave no positive number | `ValueError` at attempt start |
| `C016` | A metric declaration is invalid or clashes | `MetricError` at import |
| `W010` | A `require_all` key returns no ids | It requires nothing |
| `W011` | A requirement leaves `calls` or `reads` undeclared | That side isn't checked |
| `W012` | A metric has no docstring or example | None |
| `W013` | Two tasks of one std feeder cover the same account, pool or market | The series is fed twice |
| `W014` | A key in `engine.toml` that nothing reads, with the closest known key | The setting is ignored |

### The graph JSON

`tn engine graph` prints the configured processes, and every process they require, as JSON; `-o FILE` writes it to a file. The top level is `{"version": 3, "processes": [...]}`. Each node describes one class: name, source, docstring, restart policy, params, requirements and every member. The manager serves the same node as each process's `declaration`, and the **Requirements** tab of the dashboard's Processes page draws it.

### The config schema

`tn engine schema` prints the JSON Schema of `engine.toml`, with the installed SDK's accounts; `-o FILE` writes it to a file. See [Configuration](configuration.md#sections).

## Rehearsing on the simulator

`tn engine sim` runs the manager, the dashboard and the configured tasks over `SimMarkets`, a simulated venue behind the SDK's market interface, with no gateway and no real orders. Processes use it as `self.sdk` unchanged. It reads `engine.sim.toml` by default, an `engine.toml` with a `[sim]` table; `-d SECONDS` stops it after a while. It keeps its tasks and logs in its own database beside the config, `<name>.sim.db` for `<name>.sim.toml` or `<name>.toml` (`engine.sim.db` for both defaults), and ignores `[daemon] db`, so a sim never writes into a live manager's `engine.db`.

```toml
[sim]
seed = 5
tick = 0.02

[sim.assets.BTC]
price = "60000"
volatility = "0.002"

[sim.accounts.a]
balance = "100000"

[sim.accounts.a.markets.BTC]
asset = "BTC"
```

This defines the market `a:perp:BTC`. In the start form, a market's cell lists it as `a:perp:BTC`, *BTC/USDC perp, Simulator*, quoted in the account's `quote`. A market's base is its `[sim.assets]` name, so a form whose `AssetId` is that name (`btc`) lists its markets first, and an asset's cell lists the sim assets named like an asset ID (lowercase) by that name, ahead of the catalogue's. They take their display name and icon from the market catalogue asset of that ID or symbol (`btc` shows as Bitcoin), and list without the catalogue too. These lists follow the `[sim]` table of the current generation, and `[accounts.*]` in the same file are listed after the sim accounts. The dashboard's Simulator page (**SIM** at the top right) moves prices, changes crowd books, injects faults and checks what the tasks did to the venue; a task's **⋯** menu kills it, to restart it or to leave it down. A run is a series of generations over one venue: a restart stops the tasks, reloads the config and its modules and starts the next generation, keeping the venue unless `[sim]` changed or a task of the old generation is still running.

`seed` fixes the random draws, with faults and funding on their own generators, but a run is not repeatable: the venue ticks on the real clock. For tests, see [`simulate()`](python.md#the-simulator-in-tests).

<!-- next -->

---

← [Reference](index.md) · **Next:** [Configuration](configuration.md) →

<!-- /next -->
