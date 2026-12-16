"""`tn engine schema` and W014 (unknown keys)."""

from pathlib import Path

from tribulnation.engine.analysis.schema import engine_schema, unknown_keys

CONFIG = '''
[engine]
processes = []
procesess = []

[daemon]
port = 3121

[daemon.metrics]
enable = true

[[tasks]]
process = "p"
id = "a"
args = { anything = 1 }
arg = 1

[accounts.hl]
venue = "hyperliquid"
private_key = "$K"
privte_key = "$K"
default_leverage = 5

[sim]
anything = 1
'''


def test_unknown_keys_warn_with_the_closest_known_key(tmp_path: Path):
  path = tmp_path / 'engine.toml'
  path.write_text(CONFIG)
  found = {(d.place, d.message) for d in unknown_keys(path)}
  assert found == {
    ('engine.toml: engine', "unknown key 'procesess' is ignored (did you mean 'processes'?)"),
    ('engine.toml: daemon.metrics', "unknown key 'enable' is ignored (did you mean 'enabled'?)"),
    ('engine.toml: tasks[0]', "unknown key 'arg' is ignored (did you mean 'args'?)"),
    ('engine.toml: accounts.hl', "unknown key 'privte_key' is ignored (did you mean 'private_key'?)"),
  }


def test_schema_closes_tables_and_describes_fields():
  schema = engine_schema()
  defs = schema['$defs']
  assert defs['MetricsConfig']['additionalProperties'] is False
  assert defs['MetricsConfig']['properties']['max_series']['description']
  assert defs['Hyperliquid']['additionalProperties'] is False
  assert 'default_leverage' in defs['Hyperliquid']['properties']
  assert 'sim' in schema['properties']
