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

# Configuration

One file, `engine.toml`, configures a deployment. Every section is optional.

```toml
[engine]
processes = ["strategies.hedger:Hedger", "strategies.maker:Maker"]
stacks    = ["strategies.pair:Pair"]   # stack classes

[daemon]
host    = "localhost"
port    = 3121
socket  = "/tmp/engine-gateway.sock"   # gateway Unix socket
db      = "engine.db"                  # SQLite store
workers = 0                            # worker processes; 0 runs tasks in the manager
loop    = "asyncio"                    # or "uvloop"

[accounts.hl]                          # every venue used needs an account
venue       = "hyperliquid"
address     = "$HL_ADDRESS"            # or `public = true`, for market data only
private_key = "$HL_PRIVATE_KEY"

[[tasks]]
process = "maker"
id      = "btc"
args    = { market = "hl::BTC" }

[logging]
levels = { "tribulnation.dydx" = "INFO" }
```

## Sections

| Section | What it sets | Read by |
| --- | --- | --- |
| `[engine]` | `processes`: `module:Class[,Class...]` or `path/to/module.py:Class` targets, imported at startup; `stacks`: [stack class](../concepts/stacks.md#stack-classes) targets, the same way, loaded by the manager only | the manager, `tn engine check` |
| `[daemon]` | host, port, gateway socket, database path, workers, event loop | the launcher, the gateway, the manager, workers |
| `[daemon.logs]` | the logs API's page sizes, the log queue and batching, and rows kept per task and level | the manager |
| `[daemon.diagnostics]` | the [diagnostics](../concepts/metrics.md#diagnostics) line's interval | the manager, the gateway, workers |
| `[daemon.gc]` | [GC tuning](../concepts/metrics.md#tuning-the-loop) | the manager, the gateway, workers |
| `[daemon.stacks]` | the apply timeout, the reconcile interval, [re-apply on start](../concepts/stacks.md#engine-restarts) | the manager |
| `[daemon.metrics]` | on or off, storage tiers, `max_series` ([storage](../concepts/metrics.md#storage)) | the manager, workers |
| `[accounts.*]` | one SDK account per venue | the gateway; the manager, for its market picker |
| `[[tasks]]` | tasks started at startup, as actor `config` | the manager, `tn engine check` |
| `[logging]` | log levels of other loggers | every engine process |
| `[sim]` | the [simulated venue](cli.md#rehearsing-on-the-simulator) | `tn engine sim`, `simulate()` |

Every key, with its type, default and meaning, is in the JSON Schema `tn engine schema` prints. Point your editor at it for completion and hover docs (Taplo, Even Better TOML), and regenerate it after upgrading the engine or the SDK:

```bash
tn engine schema -o engine.schema.json
```

```toml
#:schema ./engine.schema.json
[engine]
```

Unknown keys are ignored at load. `tn engine check` warns about each one (W014).

The defaults are the API on `localhost:3121`, the gateway on `/tmp/engine-gateway.sock`, no workers, the `asyncio` loop, the store in `engine.db` and a log queue of 50,000 records. Command-line options such as `--port` and `--workers` override `[daemon]`.

A few rules apply across sections:

- **Secrets**: account values that start with `$` name an environment variable. The launcher, the gateway, the manager and workers first load `.env` from the config file's directory. A variable that is not set is an error when the config loads, unless the account is `public`.
- **Task arguments**: `args` in `[[tasks]]` holds the task's params, validated like params from any other start. They are not arguments to `run()`.
- **Missing file**: loading a path that does not exist raises an error; the engine does not fall back to defaults.

## EVEDEX wallet login

The gateway accepts the SDK's opt-in browser login in `engine.toml`:

```toml
[accounts.evedex]
venue = "evedex"
delegate_private_key = "$EVEDEX_DELEGATE_PRIVATE_KEY"
owner_address = "$EVEDEX_OWNER_ADDRESS"
api_key = "$EVEDEX_API_KEY"
login = "browser"
session_file = "~/.local/state/tribulnation/engine/evedex-session.json"

[auth.browser]
host = "127.0.0.1"
port = 3122
```

Run `tn engine start` normally. Its gateway prints the wallet-login URL; forward
port 3122 over SSH from your laptop and open it in a browser with your owner wallet.
Authorize the One-Click key and create the API key in EVEDEX before setup. Existing
`private_key` accounts keep their existing behavior. Browser mode requires compatible
SDK and typed-evedex builds, and never falls back to the owner key.

The listener only answers requests for its own origin, `http://127.0.0.1:3122` by
default. Forward the same local port (`ssh -N -L 3122:127.0.0.1:3122 user@your-vm`)
and open the printed URL as is: another local port, or `localhost` in place of
`127.0.0.1`, gets `403 Unexpected login origin`.

`session_file` is where the gateway keeps the session. Put it outside any repository
that holds `engine.toml`, as in the example; a relative path is relative to
`engine.toml`, and `~` is expanded. It must be private and on persistent storage. Two
engines on one host whose accounts share an id need their own `session_file`.

If `session_file` is left out, `tn engine start` uses
`$XDG_STATE_HOME/tribulnation/engine/<account>-session.json` (or `~/.local/state/...`
when `XDG_STATE_HOME` is not set). Only the engine applies that default: other tools
that read the same `engine.toml`, such as `tn strats report`, need `session_file` set
explicitly, so keep it in the file.

Gateway refresh is automatic after the account is acquired, and restarts reuse the
saved refresh token. When EVEDEX rejects the session (it expired or was revoked), the
gateway removes the file and prints a new login link in its log, also when it started
from a saved session. Network errors and outages are retried and keep the file.
Refresh retains the broad permissions of an owner session.

`[auth.browser]` is checked by the SDK's rules when the config loads, so `tn engine
start` stops on a bad port or on a non-loopback `host` without an HTTPS `public_url`.
This listener belongs to the gateway and is separate from the manager/dashboard
port. Full setup, HTTPS proxy configuration, supported wallets and stream-recovery
limits are in the [SDK gateway guide](https://github.com/tribulnation/sdk/blob/main/docs/gateway.md#evedex-browser-login).
The consumer still owns fill-history reconciliation after a broken stream; authentication
alone is not evidence that a strategy may resume safely.

## Logging

`[logging] levels` sets the levels of other loggers in every engine process. The SDK's venues run in the gateway, so this is how their INFO records reach the engine's log. `ENGINE_LOG_LEVELS` (`"name=LEVEL,name=LEVEL"`, also read from `.env`) overrides it per logger; a malformed value stops the engine at startup.

<!-- next -->

---

← [CLI](cli.md) · **Next:** [HTTP API](http-api.md) →

<!-- /next -->
