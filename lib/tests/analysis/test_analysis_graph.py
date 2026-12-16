"""The graph JSON read from process classes (docs: reference/cli.md#the-graph-json)."""

from typing_extensions import Any
from pathlib import Path
import json

import pytest
from analysis_helpers import desk

from tribulnation.engine.analysis.check import check_config
from tribulnation.engine.analysis.graph import (
  colocation_groups,
  process_graph,
  process_node,
)
from tribulnation.engine.analysis.wire import ProcessDecl, ProcessGraph
from tribulnation.engine.process import BaseParams, Handle, Process


@pytest.fixture
def graph(tmp_path: Path) -> ProcessGraph:
  """The graph of the `desk` set, read from a copy in `tmp_path`."""
  with desk(tmp_path) as config:
    report = check_config(config)
    return process_graph(report.processes, tmp_path)


def node(graph: ProcessGraph, name: str) -> ProcessDecl:
  """One process's node."""
  return next(p for p in graph['processes'] if p['name'] == name)


def test_the_graph_has_every_required_process(graph: ProcessGraph):
  assert graph['version'] == 3
  assert [p['name'] for p in graph['processes']] == ['trader', 'order-book', 'feed']


def test_a_node_names_its_class_and_place(graph: ProcessGraph):
  feed = node(graph, 'feed')
  assert (feed['type'], feed['file'], feed['line']) == ('Feed', 'desk/feed.py', 21)
  assert feed['target'] == 'desk.feed:Feed'
  assert feed['doc'] == "Publishes a market's mid and trades."
  assert feed['id'] == 'self.params.market'
  assert feed['restart']['on'] == 'error' and feed['restart']['delay'] == 1.0
  assert (feed['setup'], feed['shutdown']) == (None, None)


def test_setup_and_shutdown_docs(graph: ProcessGraph):
  trader = node(graph, 'trader')
  assert trader['setup'] == "Load the market's rules."
  assert trader['shutdown'] == 'Cancel the orders.'
  assert trader['id'] is None


def test_colocation_groups_are_transitive(graph: ProcessGraph):
  assert node(graph, 'trader')['colocation'] == ['feed', 'order-book']
  assert node(graph, 'feed')['colocation'] == ['order-book', 'trader']


def test_params_carry_types_schemas_docs_and_task_references(graph: ProcessGraph):
  params = {p['name']: p for p in node(graph, 'trader')['params']}
  assert params['market']['type'] == 'MarketSpec' and params['market']['required']
  assert params['market']['doc'] == 'Market traded.'
  book = params['book']
  assert (book['type'], book.get('process')) == ('OrderBook', 'order-book')
  assert book['schema']['format'] == 'task-id'
  assert (
    params['hedges']['type'] == 'list[str]' and params['hedges'].get('default') == []
  )
  assert params['tick']['schema']['exclusiveMinimum'] == 0
  assert params['tick'].get('default') == 0.5 and not params['tick']['required']


def test_requirements_carry_options_uses_and_key_text(graph: ProcessGraph):
  book, hedges = node(graph, 'trader')['requires']
  assert book == {
    'name': 'book',
    'line': 39,
    'process': 'order-book',
    'type': 'OrderBook',
    'all': False,
    'optional': False,
    'colocate': True,
    'when': None,
    'when_kind': None,
    'key': 'self.params.book',
    'calls': ['place'],
    'reads': [],
    'doc': 'The book placed on.',
  }
  assert (hedges['all'], hedges['optional'], hedges['when_kind']) == (
    True,
    True,
    'predicate',
  )
  assert hedges['when'] == 'lambda h: h.available'
  assert (
    hedges['key'] == '{m: FeedParams(market=m, depth=1) for m in self.params.hedges}'
  )
  [feed] = node(graph, 'order-book')['requires']
  assert (feed['when'], feed['when_kind'], feed['reads']) == (
    'live',
    'state',
    ['mid', 'trades'],
  )


def test_members_carry_types_defaults_and_docs(graph: ProcessGraph):
  feed = node(graph, 'feed')
  live, mid, wide = feed['states']
  assert (live['name'], live['type'], live['default'], live['doc']) == (
    'live',
    'bool',
    False,
    'Connected to the venue.',
  )
  assert (mid['type'], mid['default']) == ('Decimal', 0)
  assert (wide['name'], wide['type'], wide.get('derived'), wide['default']) == (
    'wide',
    'bool',
    True,
    None,
  )
  assert feed['streams'] == [
    {'name': 'trades', 'line': 40, 'type': 'int', 'doc': 'Trade sizes, as they print.'}
  ]
  [snapshot] = feed['rpcs']
  assert snapshot['timeout'] == 2.0 and snapshot['returns'] == 'list[int]'
  assert snapshot['args'] == [
    {'name': 'depth', 'type': 'int', 'keyword': False, 'default': 5},
    {'name': 'fresh', 'type': 'bool', 'keyword': True, 'default': False},
  ]


def test_loops_and_handlers(graph: ProcessGraph):
  [trade] = node(graph, 'trader')['loops']
  assert trade['every'] == 'self.params.tick' and trade['doc'] == 'Place one order.'
  assert trade['wake'] == [{'require': 'hedges', 'member': 'mid'}]
  assert node(graph, 'feed')['loops'][0]['every'] == 1.0
  [handler] = node(graph, 'order-book')['handlers']
  assert handler == {
    'name': 'on_trade',
    'source': {'require': 'feed', 'member': 'trades'},
    'line': 47,
    'all': False,
    'kind': 'stream',
    'doc': 'Count a trade.',
    'queue': 50,
    'overflow': 'latest',
  }


def test_the_graph_round_trips_through_json(graph: ProcessGraph):
  assert json.loads(json.dumps(graph)) == graph


class Plain(Process[BaseParams], name='plain'):
  """No source outside the root."""

  async def run(self): ...


def test_a_file_outside_the_root_is_null(tmp_path: Path):
  data: Any = process_node(Plain, tmp_path)
  assert data['file'] is None and data['line'] > 0 and data['target'].endswith(':Plain')
  assert colocation_groups([Plain]) == [['plain']]


class Partly(Process[BaseParams], name='partly'):
  """Checks its calls on Plain, not its reads; nothing on its second Plain."""

  @Handle.require(Plain, calls=[])
  def checked(self) -> str:
    """Calls checked."""
    return 'a'

  @Handle.require(Plain)
  def loose(self) -> str:
    """Neither side checked."""
    return 'b'

  async def run(self): ...


def test_an_unchecked_side_is_null(tmp_path: Path):
  data: Any = process_node(Partly, tmp_path)
  assert [(r['name'], r['calls'], r['reads']) for r in data['requires']] == [
    ('checked', [], None),
    ('loose', None, None),
  ]


class PacedParams(BaseParams):
  """Params of `Paced`."""

  pace: float = 1.0


def slowest(paced: 'Paced') -> float:
  """Not one return: shown by name."""
  pace = paced.params.pace
  return max(pace, 1.0)


class Paced(Process[PacedParams], name='paced'):
  """Loops timed by a lambda and by a function of several statements."""

  @Process.loop(every=lambda self: self.params.pace * 2)
  async def doubled(self): ...

  @Process.loop(every=slowest)
  async def slow(self): ...


def test_an_every_function_shows_its_expression_or_its_name(tmp_path: Path):
  data: Any = process_node(Paced, tmp_path)
  assert [loop['every'] for loop in data['loops']] == [
    'self.params.pace * 2',
    'slowest',
  ]
