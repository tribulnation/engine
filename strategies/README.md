# Tribulnation Strategies

Built-in strategies for the [Tribulnation engine](https://github.com/tribulnation/engine): one process per module, written against the engine's and the SDK's public API only.

```bash
pip install "tribulnation-engine[strategies]"
tn engine init
```

With the package installed, `tn engine init` lists every strategy in `engine.toml`'s `processes`, after the example's entry. Delete a line to drop that strategy.

Each strategy has a page with its full source in the engine docs: [Strategies](https://github.com/tribulnation/engine/blob/main/docs/strategies/index.md).

Versions are released separately from the engine, tagged `strategies-v<version>`, and each pins the range of engine versions it works with.
