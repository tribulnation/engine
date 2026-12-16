# Contributing

Bug reports, fixes, docs improvements and new strategies are all welcome. For anything larger than a small fix, open an issue first so we can agree on the approach.

## Setup

The engine package is in `lib/`, the dashboard (SvelteKit) in `ui/`, and the built-in strategies (`tribulnation-strategies`, a separate package) in `strategies/`.

```bash
git clone https://github.com/tribulnation/engine.git
cd engine
cp README.md lib/README.md          # the package readme, as CI copies it
python -m venv .venv
.venv/bin/pip install -e './lib[test,uvloop]' -e './strategies[test]' pyright ruff
```

For the dashboard: `cd ui && npm ci`. Until `npm run build` has run, the manager serves the API but `/` answers 404. `npm run dev` proxies `/api` to a running manager.

## Checks

CI runs these on every pull request. Run them before you push:

```bash
.venv/bin/ruff check --config ruff.toml strategies
.venv/bin/ruff format --config ruff.toml --check strategies
.venv/bin/pyright lib/src strategies/src
.venv/bin/pytest lib/tests -q -n auto
.venv/bin/pytest strategies/tests -q
cd ui && npm test && npm run build
```

`ruff.toml` is shared across our repositories, so don't edit it here.

## Docs

The docs are Markdown in `docs/`, and `docs/docs.yml` sets their order. They're read on GitHub and on the website. Tests check links, anchors, `docs.yml` and page footers. After adding, moving or retitling a page, run `python lib/tests/test_docs.py --fix`.

A change to behaviour updates the docs in the same pull request.

## New strategies

A strategy is one small module that someone can read in one sitting. If it grows past that, split it or make it simpler.

1. Add `strategies/src/tribulnation/strategies/<module>.py` with a `<Name>Params` model and a `<Name>(Process[<Name>Params], name='<kebab-name>')` class. Use only the engine's and the SDK's public API.
2. Register it in `PROCESSES` in `strategies/src/tribulnation/strategies/__init__.py`.
3. Add `strategies/tests/test_<module>.py` that runs it on the simulator (`tribulnation.engine.sim.harness.simulate`).
4. Add `docs/strategies/<module>.md`: what it does, its params, how it behaves at the edges, and the module's full source in a Python block. Add a row to `docs/strategies/index.md` and an entry in `docs/docs.yml`.

`strategies/tests/test_strategy_docs.py` fails if a strategy has no page or the page's source doesn't match the file. When you change a strategy, paste the file into its page again.

## Releases

Maintainers release by merging a branch:

1. **Engine:** bump `version` in `lib/pyproject.toml` on a `release/engine` branch and merge it to `main`.
2. **Strategies:** bump `version` in `strategies/pyproject.toml` on a `release/strategies` branch and merge it.

The release workflow checks that the version went up, publishes to PyPI and creates the tag and GitHub release. Other merges don't publish anything. [Internals › Releases](docs/internals/index.md#releases) explains how the two packages' version ranges pin each other.

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).
