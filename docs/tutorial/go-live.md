<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><b>Tutorial</b></td>
<td align="center"><a href="../concepts/index.md">Concepts</a></td>
<td align="center"><a href="../strategies/index.md">Strategies</a></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><a href="../internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# Go live

The simulator and a real venue are the same thing to your code: `self.sdk`. Going live changes the config, not `mid.py` or `quote.py`.

## Watch a real market

Market data needs no keys. Create `engine.toml`, next to `engine.sim.toml`:

```toml
[engine]
processes = ["mid:Mid", "quote:Quote"]

[accounts.hl]
venue  = "hyperliquid"
public = true

[[tasks]]
process = "mid"
id      = "btc"
args    = { market = "hl::BTC" }
```

The `[sim]` tables are gone. In their place, `[accounts.hl]` is a real venue, Hyperliquid, opened read-only with `public = true`. The market is now `hl::BTC`.

Check the config, then start the engine:

```bash
tn engine check
tn engine start
```

`tn engine check` loads every process and validates every task without running anything. `tn engine start` serves the same dashboard at http://localhost:3121, and `mid/btc` now shows the real price.

## Trade

To place orders, the account needs keys. Give them by name in `engine.toml`:

```toml
[accounts.hl]
venue       = "hyperliquid"
address     = "$HL_ADDRESS"
private_key = "$HL_PRIVATE_KEY"
```

Put the values in a file called `.env` in the same directory, and keep that file out of git:

```bash
HL_ADDRESS=0x...
HL_PRIVATE_KEY=0x...
```

Restart the engine. `quote` is loaded but not started, because no `[[tasks]]` entry names it.

> [!WARNING]
> `Quote` is a tutorial, not a strategy. On a real venue it buys with real money when the price drops 1%, and it never sells. If you start it, keep the size small and stop it yourself.

```bash
tn engine task start quote btc -p market=hl::BTC -p qty=0.001
```

## Recap

Live is another config file: `[accounts]` where `[sim]` was, and keys in `.env`. The processes, the dashboard and the commands are the ones you rehearsed with.

`tn engine init` writes a starting `engine.toml` with an account for every supported venue. See [Quickstart](../quickstart.md) and [Configuration](../reference/configuration.md).

## Where to go next

1. [Concepts](../concepts/index.md): how each part works, in depth.
2. [Strategies](../strategies/index.md): ready-made processes with their full source.
3. [Reference](../reference/index.md): every command, setting and API.

<!-- next -->

---

← [Full control: `run()`](run.md) · **Next:** [Concepts](../concepts/index.md) →

<!-- /next -->
