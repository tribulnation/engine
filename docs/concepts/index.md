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

# Concepts

> [!NOTE]
> <!-- tldr -->
> A process is a class, a task is one keyed instance of it with fixed params, and an attempt is one run of that task. Everything else builds on these three words.

| Word | Example | What it is |
| --- | --- | --- |
| Process | `class Maker(Process[MakerParams])` | A class: its params model, its declarations and its code. |
| Task | `maker/btc` | A key, process name and id, with params fixed when it starts. At most one active task per key. |
| Attempt | `maker/btc#3` | One run of the task: a fresh instance with fresh States, Streams and handles. A restart is a new attempt of the same task. |

A task's params never change while it runs. To change them, restart the task with new ones (`restart(params)`); there is no live update. The requirements a task declares are computed from its params alone, so the whole dependency graph is known before anything runs. It can be checked, drawn and started in order.

The [tutorial](../tutorial/index.md) introduces these one at a time. The pages in this section explain how each part works:

- [Processes](processes.md): params, `run()` and `shutdown()`, States, Streams, RPCs, loops and handlers.
- [Requirements and Handles](requirements.md): how one task uses another, and what happens when it goes away.
- [Supervision](supervision.md): statuses, restart policies, cleanup, stops and auto-stop.
- [Gateway and Workers](workers.md): how tasks reach venues, and how to spread them over several processes.
- [Stacks](stacks.md): named groups of tasks, planned, applied and kept as declared.
- [Metrics and Diagnostics](metrics.md): what the engine measures, and how to add your own metrics.

<!-- next -->

---

← [Tutorial Go live](../tutorial/go-live.md) · **Next:** [Processes](processes.md) →

<!-- /next -->
