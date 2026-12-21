"""Built-in strategies for the Tribulnation engine, one process per module.

`tn engine init` lists `PROCESSES` in the new `engine.toml` when this package is installed.
"""

PROCESSES: tuple[str, ...] = (
  'tribulnation.strategies.spread_watch:SpreadWatch',
  'tribulnation.strategies.dca:Dca',
  'tribulnation.strategies.hedged_taker:HedgedTaker',
  'tribulnation.strategies.hedged_maker:HedgedMaker',
)
"""Process targets (`<module>:<Class>`) of every strategy in the package, in the order `engine.toml` lists them."""
