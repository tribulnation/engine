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

# Rehearse with faults

Clicking a fault tests one bad moment. Writing the faults in the config rehearses a whole bad day, the same way on every run.

Change `engine.sim.toml`:

```toml
[engine]
processes = ["mid:Mid", "quote:Quote"]

[[tasks]]
process = "quote"
id      = "btc"
args    = { market = "sim:perp:BTC" }

[sim.assets.BTC]
price  = "60000"
script = [[40, "58000"]]

[sim.assets.ETH]
price = "3000"

[sim.accounts.sim.markets.BTC]
asset = "BTC"

[sim.accounts.sim.markets.ETH]
asset = "ETH"

[[sim.faults]]
kind   = "reject"
method = "place_order"
start  = 10
count  = 2

[[sim.faults]]
kind     = "outage"
start    = 20
duration = 10
```

Three things are new, each timed in seconds from the start:

1. `script` on BTC is a **jump**: at 40 s the price drops to 58000, about 3%.
2. The first `[[sim.faults]]` entry is two **rejects**: from 10 s on, the venue refuses the next 2 orders.
3. The second is a **disconnect**: from 20 s, every call to the venue fails for 10 seconds.

## Run it

`-d` stops the simulator after that many seconds:

```bash
tn engine sim -d 60
```

Click **SIM**, then the **Faults** tab. Both rules are listed, with how often each has applied so far:

![The Faults tab of the Simulator page, with the two faults from the config, both spent: a reject on place_order and an outage everywhere. Their Applied counts are outlined in red: 2 times and 12 times.](../media/tutorial/faults.png)

## What the rehearsal shows

**The rejects** cost a restart each, as in the last step: twice, 2 seconds without a bid.

**The disconnect** is rougher:

```
09:15:11  tribulnation.engine.runtime.supervisor    run failed
tribulnation.sdk.core.exc.NetworkError: NetworkError(sim: sim is unreachable)
09:15:11  tribulnation.engine.runtime.stopping      dependency lost: source (mid/btc)
09:15:11  tribulnation.engine.runtime.supervisor    shutdown('dependency') failed
tribulnation.sdk.core.exc.NetworkError: NetworkError(sim: sim is unreachable)
09:15:11  tribulnation.engine.runtime               auto-start mid/btc by quote/btc
```

1. `mid/btc` failed first. It has no restart policy, so it ended there.
2. `quote/btc` lost its requirement and was stopped. Its `shutdown()` could not reach the venue either, so the bid stayed in the book for the whole disconnect.
3. Every 2 seconds `quote/btc` tried again and started `mid/btc` again. When the venue came back, both ran, and `setup()` cancelled the stale bid.

**The jump** went through the bid. The **Markets** tab shows what that left behind:

![The Markets tab of the Simulator page after the jump: BTC near 58,000, and the market sim:perp:BTC with its position, +0.01, outlined in red. The line under the title says 1 check is failing.](../media/tutorial/position.png)

`Quote` bought 0.01 BTC, and nothing in it ever sells. The **Checks** tab flags the same position.

None of this is the engine failing. It is what your code does on a bad day, and you have now seen it without losing money. What to do about each one is a decision for your strategy.

## Recap

`[[sim.faults]]` schedules faults and `script` schedules prices. The Simulator page shows what applied and what it left on the venue.

On the Faults tab, **What each fault does** explains each kind of fault. To run a rehearsal as a test, see [The simulator in tests](../reference/python.md#the-simulator-in-tests).

<!-- next -->

---

← [Restarts and `shutdown()`](restarts.md) · **Next:** [Full control: `run()`](run.md) →

<!-- /next -->
