"""Plug-in metrics in the graph JSON and in `tn engine check`: MetricDecl, C016, W012."""

from pathlib import Path
import json

from analysis_helpers import desk

from tribulnation.engine.analysis.check import check_config
from tribulnation.engine.analysis.graph import process_graph
from tribulnation.engine.manager.wire import process_data

METER = '''
from tribulnation.engine import BaseParams, Process, State
from tribulnation.engine.metrics import Bands, Counter, Explain, Gauge, Histogram, diagram


class Meter(Process[BaseParams], name='meter'):
  edge = Histogram('bps', labels=('market',), range=(-20, 40),
    explain=Explain(formula='side * (hedge - quote) / mid * 1e4', example=3.3,
                    diagram=diagram.distance(a='our quote', b='hedge price')),
    bands=Bands(on='p50', warn=2, bad=0, worse='lower'))
  """Edge of each quote against the hedge price."""

  pauses = Counter('count')
  """Quoting pauses."""

  async def run(self): ...
'''

CLASH = (
  '''
from tribulnation.engine import BaseParams, Process, State
from tribulnation.engine.metrics import Explain, Gauge


class Base(Process[BaseParams], name='clash-base'):
  level = State[float](0.0)

  async def run(self): ...


class Long(Process[BaseParams], name='long'):
  wordy = Gauge('quote', explain=Explain(example=1))
  """'''
  + 'x' * 401
  + '''"""

  async def run(self): ...
'''
)

BROKEN = """
from tribulnation.engine import BaseParams, Process
from tribulnation.engine.metrics import Histogram


class Broken(Process[BaseParams], name='broken'):
  edge = Histogram('bps')

  async def run(self): ...
"""


def test_metrics_reach_the_graph_and_process_data(tmp_path: Path):
  with desk(
    tmp_path, '', extra=', "desk.meter:Meter"', files={'meter.py': METER}
  ) as config:
    report = check_config(config)
    meter = next(c for c in report.processes if c.name == 'meter')
    graph = process_graph([meter], tmp_path)
    data = process_data(meter, root=tmp_path)
  [node] = graph['processes']
  edge, pauses = node['metrics']
  assert edge['id'] == 'meter:edge' and edge['kind'] == 'histogram'
  assert edge['labels'] == ['market'] and edge['range'] == [-20.0, 40.0]
  assert edge['explain']['text'] == 'Edge of each quote against the hedge price.'
  assert edge['explain']['diagram'] == {
    'template': 'distance',
    'bindings': {'a': 'our quote', 'b': 'hedge price'},
  }
  assert edge['bands'] == {'on': 'p50', 'warn': 2, 'bad': 0, 'worse': 'lower', 'abs': False}
  assert edge['line'] == 7 and len(edge['def_hash']) == 12
  assert pauses['explain'] == {
    'text': 'Quoting pauses.',
    'formula': None,
    'example': None,
    'diagram': None,
  }
  assert data['metrics'] == ['edge', 'pauses']
  assert data['declaration']['metrics'] == node['metrics']
  json.dumps(graph)
  found = [d for d in report.diagnostics if d.code == 'W012']
  assert [d.place for d in found] == ['desk/meter.py:13']
  assert 'Meter.pauses' in found[0].message


SHADOW = """
from tribulnation.engine import BaseParams, Process, State
from tribulnation.engine.metrics import Explain, Gauge


class Base(Process[BaseParams], name='clash-base'):
  level = State[float](0.0)

  async def run(self): ...


class Clash(Base, name='clash'):
  level = Gauge('quote', explain=Explain(example=1))
"""


def test_c016_long_text(tmp_path: Path):
  extra = ', "desk.clash:Long"'
  with desk(tmp_path, '', extra=extra, files={'clash.py': CLASH}) as config:
    found = [d for d in check_config(config).diagnostics if d.code == 'C016']
  assert [d.message for d in found] == ['Long.wordy: explanation is 401 characters; at most 400']
  assert all(d.severity == 'error' for d in found)


def test_a_metric_shadowing_a_state_fails_at_class_creation(tmp_path: Path):
  """Rule 2.6: a name is a metric or a State, never both, anywhere in the MRO."""
  with desk(tmp_path, '', extra=', "desk.shadow:Clash"', files={'shadow.py': SHADOW}) as config:
    found = check_config(config).diagnostics
  assert any('level is both a metric and a State' in d.message for d in found)


def test_a_bad_declaration_stops_the_load(tmp_path: Path):
  with desk(
    tmp_path, '', extra=', "desk.broken:Broken"', files={'broken.py': BROKEN}
  ) as config:
    [found] = check_config(config).diagnostics
  assert found.code == 'C000'
  assert 'needs range=(lo, hi)' in found.message


def test_w013_double_std_feeders():
  """Rule 1.5: two feeder tasks of one class on one account, pool or market."""
  from types import SimpleNamespace

  from tribulnation.engine.analysis.metrics import double_feeders

  AccountCollateral = type('AccountCollateral', (), {})
  OrderManager = type('OrderManager', (), {})
  active = {
    ('account-collateral', 'a1'): SimpleNamespace(process=AccountCollateral, params={'account': 'sim_a'}),
    ('account-collateral', 'a2'): SimpleNamespace(process=AccountCollateral, params={'account': 'sim_a'}),
    ('order-manager', 'sim_a'): SimpleNamespace(process=OrderManager, params={}),
  }
  found = double_feeders(active, Path('/x/engine.toml'))
  assert [(d.code, d.severity) for d in found] == [('W013', 'warning')]
  assert 'account-collateral/a1, account-collateral/a2' in found[0].message


INHERITED = """
from tribulnation.engine import BaseParams, Process
from tribulnation.engine.metrics import Counter


class Base(Process[BaseParams]):
  pauses = Counter('count')

  async def run(self): ...


class Child(Base, name='child'):
  pass
"""


def test_w012_on_a_metric_a_base_class_declares(tmp_path: Path):
  """Once, on the subclass's copy (the scan also covers base classes, for requirements)."""
  with desk(
    tmp_path, '', extra=', "desk.inherited:Child"', files={'inherited.py': INHERITED}
  ) as config:
    found = [d for d in check_config(config).diagnostics if d.code == 'W012']
  assert [d.place for d in found] == ['desk/inherited.py:7']
  assert 'Child.pauses' in found[0].message
