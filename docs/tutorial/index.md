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

# Tutorial

Build one small process, step by step. Each page changes one file, runs it and shows the result.

Everything runs on the engine's simulator: a simulated venue with moving prices. You need no account, no keys and no money.

## Before you start

You need Python 3.12 or later.

```bash
mkdir engine-tutorial && cd engine-tutorial
pip install tribulnation-engine
```

This also installs the `tn` command, which every page uses.

## Steps

1. [First process](first-process.md): read an order book on a timer and log its mid price.
2. [State](state.md): show a value live on the dashboard.
3. [Params](params.md): start the same process for another market, from a form.
4. [Requirements](requirements.md): a second task that reads the first, through a handler.
5. [Restarts and `shutdown()`](restarts.md): place an order, fail, recover and clean up.
6. [Rehearse with faults](faults.md): rejects, a disconnect and a price jump on the simulator.
7. [Full control: `run()`](run.md): write the task's whole run yourself, for a stream you hold open.
8. [Go live](go-live.md): the same code on a real venue.

Each step's finished files are in [`docs/tutorial/src`](https://github.com/tribulnation/engine/tree/main/docs/tutorial/src).

<!-- next -->

---

← [Quickstart](../quickstart.md) · **Next:** [First process](first-process.md) →

<!-- /next -->
