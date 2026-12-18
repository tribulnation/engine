<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><a href="../tutorial/index.md">Tutorial</a></td>
<td align="center"><a href="../concepts/index.md">Concepts</a></td>
<td align="center"><b>Strategies</b></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><a href="../internals/index.md">Internals</a></td>
</tr></table>
<!-- /github-only -->

# Strategies

> [!NOTE]
> <!-- tldr -->
> Ready-made processes from the `tribulnation-strategies` package. Install it and `tn engine init` lists them in `engine.toml`; delete a line to drop one.

```bash
pip install "tribulnation-engine[strategies]"
tn engine init
```

The package is released on its own, and each version pins the range of engine versions it works with. With it installed, `tn engine init` writes every strategy into `processes`, after the example's entry:

```toml
[engine]
processes = [
  "processes.depth_listener:DepthListener",
  # Built-in strategies (tribulnation-strategies); delete a line to drop one.
  "tribulnation.strategies.spread_watch:SpreadWatch",
  "tribulnation.strategies.dca:Dca",
  "tribulnation.strategies.hedged_taker:HedgedTaker",
  "tribulnation.strategies.hedged_maker:HedgedMaker",
]
```

A listed strategy is loaded, not started: start a task of it from the dashboard, the CLI or `[[tasks]]`, as for your own processes. In an existing project, add the line yourself.

Each strategy is one module, written with the engine's and the SDK's public API only, and its page shows its full source. To change one, copy it into your own `processes/` package and list your copy instead.

| Process | Target | What it does |
| --- | --- | --- |
| `spread-watch` | `tribulnation.strategies.spread_watch:SpreadWatch` | [Spread watch](spread_watch.md): keeps a market's bid-ask spread in States and logs it; places no orders |
| `dca` | `tribulnation.strategies.dca:Dca` | [DCA](dca.md): buys a fixed amount at market on a fixed interval, optionally under a price cap |
| `hedged-taker` | `tribulnation.strategies.hedged_taker:HedgedTaker` | [Hedged taker](hedged_taker.md): takes one perp market while it beats another by an edge, hedging each fill on the other at once |
| `hedged-maker` | `tribulnation.strategies.hedged_maker:HedgedMaker` | [Hedged maker](hedged_maker.md): quotes one perp market at a fixed edge against another, hedging each fill on the other at once |

<!-- next -->

---

← [Concepts Metrics and Diagnostics](../concepts/metrics.md) · **Next:** [Spread Watch](spread_watch.md) →

<!-- /next -->
