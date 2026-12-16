<!-- github-only -->
<table><tr>
<td align="center"><a href="../index.md">Docs</a></td>
<td align="center"><a href="../tutorial/index.md">Tutorial</a></td>
<td align="center"><a href="../concepts/index.md">Concepts</a></td>
<td align="center"><a href="../strategies/index.md">Strategies</a></td>
<td align="center"><a href="../reference/index.md">Reference</a></td>
<td align="center"><b>Internals</b></td>
</tr></table>
<!-- /github-only -->

# Internals

> [!NOTE]
> <!-- tldr -->
> How the engine works inside, for contributors. Where these pages and the code disagree, the code wins.

## Processes on a host

`tn engine start` is a launcher that runs no task. It starts the SDK gateway, then the manager, and stops them in reverse order. The manager serves the HTTP API and the dashboard, keeps `engine.db`, and runs every task in one `Runtime`, or, with workers, becomes a `Coordinator` over worker processes that each run a `Runtime`. The dashboard and clients talk JSON to the manager; the coordinator and workers exchange pickled frames over Unix sockets ([the wire](workers.md#the-wire)); the manager or each worker talks to the gateway with the SDK's protocol.

## Design rules

- **Binding seam**: process classes never import the runtime. Everything a live instance reaches (handles, cells, publishers, `self.tasks`) goes through one protocol, `Binding`, so the same class runs unchanged when its target lives on another worker.
- **Static graph**: key functions read only params and id, so requirements are known before anything runs.
- **One control plane**: the HTTP API, the CLI, the dashboard, `self.tasks` and stacks all end in the same five methods: start, stop, restart, get and list.
- **No implicit trading logic**: the engine never checks, retries or resubmits a venue call.
- **Fail closed**: a dead worker's explicit tasks are not restarted, an outside takeover detaches a stack, and an abandoned run keeps its key blocked.

## Developing

The package is in `lib/`; the dashboard (SvelteKit, shipped in the package as static files) is in `ui/`; the built-in strategies, a separate package (`tribulnation-strategies`), are in `strategies/`.

```bash
cp README.md lib/README.md    # the package readme, copied as CI does
cd lib && python -m venv .venv && .venv/bin/pip install -e '.[test,uvloop]' pyright
.venv/bin/pytest tests -q -n auto   # parallel, as CI runs them (pytest-xdist)
.venv/bin/pyright src
.venv/bin/pip install -e '../strategies[test]'   # the strategies, against this engine
.venv/bin/pytest ../strategies/tests -q && .venv/bin/pyright ../strategies/src
cd ../ui && npm ci && npm test && npm run build
```

Until `npm run build` has run, the manager serves the API but `/` answers 404; `npm run dev` in `ui/` proxies `/api` to a running manager.

The tests also check these docs: links and anchors, `docs.yml`, section bars and footers, and references in code comments, which point into the docs as `docs: concepts/supervision.md#restart-policy`. After adding, moving or retitling a page, run `python lib/tests/test_docs.py --fix`.

## Releases

CI type-checks the package and runs its tests against the newest supported SDK on every pull request and push to `main`, and against the lowest one on pushes to `main` and on the release pull request. To release, bump `version` in `lib/pyproject.toml` on a `release/engine` branch and merge it to `main`. The release workflow checks that the version went up, publishes to PyPI through a trusted publisher, and creates a `v<version>` tag and GitHub release. Other merges don't publish.

`tribulnation-strategies` is released the same way from a `release/strategies` branch; CI checks that its `version` in `strategies/pyproject.toml` is above the last `strategies-v<version>` tag, and the release creates that tag. CI installs both packages from the tree, so the strategies are always tested against the engine beside them. Their `tribulnation-engine` range and the engine's `strategies` extra pin each other: when an engine release leaves the range (say for 0.15), the same `release/engine` pull request moves the range (`tribulnation-engine>=0.15,<0.16`) and the strategies' version (0.2.0), and raises the extra to match (`tribulnation-strategies>=0.2,<0.3`). A `release/strategies` pull request then publishes the strategies; until it merges, the new engine's `strategies` extra can't be installed.

<!-- next -->

---

← [Reference Upgrading](../reference/upgrading.md) · **Next:** [How a Task Runs](task-lifecycle.md) →

<!-- /next -->
