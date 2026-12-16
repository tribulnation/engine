"""Metric declarations: validation, def_hash, binding through `self`."""

from typing_extensions import Any, Literal, cast
from types import SimpleNamespace

import pytest

from tribulnation.engine.metrics import (
  Bands,
  Counter,
  Explain,
  Gauge,
  Histogram,
  MetricError,
  diagram,
  registry,
)
from tribulnation.engine.metrics.decl import problems
from tribulnation.engine.process import BaseParams, Process


class Quoter(Process[BaseParams], name='quoter'):
  """Declares one of each kind."""

  quote_edge = Histogram(
    'bps',
    labels=('market',),
    range=(-20, 40),
    explain=Explain(
      formula='side * (hedge - quote) / mid * 1e4',
      example=3.3,
      diagram=diagram.distance(a='our quote', b='hedge price'),
    ),
    bands=Bands(on='p50', warn=2, bad=0, worse='lower'),
  )
  """Edge of each quote against the hedge price."""

  pauses = Counter('count')
  """Quoting pauses."""

  unhedged = Gauge('quote', labels=('market',))

  async def run(self): ...


class FakeBinding:
  id = 'btc'


def instance() -> Quoter:
  q = Quoter.__new__(Quoter)
  q.binding = cast(Any, FakeBinding())
  return q


def test_members_collect_metrics():
  assert list(Quoter.members.metrics) == ['quote_edge', 'pauses', 'unhedged']
  assert Quoter.quote_edge.id == 'quoter:quote_edge'
  assert Quoter.quote_edge.slots == 62


def test_binding_through_self_is_cached_and_attributed():
  registry.reset()
  registry.take()
  q = instance()
  handle = q.pauses
  assert handle is q.pauses
  q.pauses.inc()
  q.pauses.inc(2)
  q.quote_edge.observe(3.0, market='BTC')
  rows = {r[1]: r for r in registry.take()}
  assert rows['quoter:pauses'][0] == 'quoter/btc'
  assert rows['quoter:pauses'][7:9] == (2, 3.0)
  assert rows['quoter:quote_edge'][5] == 'BTC'


def test_unbound_instance_is_dropped_not_raised():
  registry.reset()
  registry.take()
  q = Quoter.__new__(Quoter)
  q.pauses.inc()
  rows = registry.take()
  assert [r[1] for r in rows] == ['metrics.dropped']


def test_def_hash_depends_on_kind_unit_and_buckets():
  a = Histogram('bps', range=(0, 10), name='a')
  b = Histogram('bps', range=(0, 10), name='b', labels=('market',))
  c = Histogram('bps', range=(0, 20), name='c')
  assert a.def_hash == b.def_hash != c.def_hash
  assert Gauge('quote', name='g').def_hash != Counter('quote', name='g').def_hash


@pytest.mark.parametrize(
  ('kwargs', 'message'),
  [
    ({'unit': 'parsecs'}, 'unit'),
    ({'labels': ('task',)}, 'label'),
    ({'labels': ('market', 'market')}, 'repeat'),
    ({'unit': 'bps'}, 'range'),
    ({'range': (5, 1)}, 'lo < hi'),
    ({'explain': Explain(text='x')}, 'example'),
    ({'explain': Explain(text='x' * 401, example=1)}, '400'),
    ({'explain': Explain(example=1, diagram=diagram.Diagram('pie'))}, 'template'),
    (
      {
        'explain': Explain(
          example=1, diagram=diagram.Diagram('latency', {'start': 'a'})
        )
      },
      'bindings',
    ),
    (
      {'explain': Explain(example=1, diagram=diagram.latency(start='a' * 41, end='b'))},
      '40',
    ),
    ({'bands': Bands(on='rate', warn=1, bad=2)}, 'not valid'),
    ({'bands': Bands(on='p99', warn=2, bad=1)}, 'past warn'),
    ({'bands': Bands(on='p99', warn=float('nan'), bad=1)}, 'numbers'),
    ({'bands': Bands(on='p99')}, 'warn, bad or both'),
  ],
)
def test_validation(kwargs: dict[str, Any], message: str):
  args = {'unit': 's', **kwargs}
  unit = args.pop('unit')
  with pytest.raises(MetricError, match=message):
    Histogram(unit, name='h', **args)


def test_bad_name_and_gauge_range():
  with pytest.raises(MetricError, match='name'):
    Counter('count', name='Bad-Name')
  with pytest.raises(MetricError, match='only applies'):
    Gauge('quote', name='g', range=(0, 1))


def test_class_creation_fails_on_bad_metric():
  with pytest.raises(MetricError, match='example'):

    class Bad(Process[BaseParams], name='bad-metric'):
      x = Counter('count', explain=Explain(text='no example'))

      async def run(self): ...


def test_definition_has_explain_and_default_diagram():
  data = Quoter.pauses.definition(doc='Quoting pauses.')
  assert data['explain']['text'] == 'Quoting pauses.'
  assert data['explain']['diagram']['template'] == 'rate'
  assert data['explain'].get('diagram_default')
  edge = Quoter.quote_edge.definition()
  assert edge['explain']['diagram'] == {
    'template': 'distance',
    'bindings': {'a': 'our quote', 'b': 'hedge price'},
  }
  assert edge['bands'] == {'on': 'p50', 'warn': 2, 'bad': 0, 'worse': 'lower', 'abs': False}
  assert len(edge['bounds']) == 61


def test_builtins_and_std_are_valid_and_explained():
  from tribulnation.engine.metrics.builtin import BUILTINS
  from tribulnation.engine.metrics.std import STD

  for metric in (*BUILTINS, *STD):
    assert problems(metric) is None
    assert metric.explain is not None and metric.explain.text
    assert metric.explain.diagram is not None
  assert len({m.name for m in (*BUILTINS, *STD)}) == len(BUILTINS) + len(STD)


def test_bands_state():
  higher = Bands(on='p99', warn=1, bad=2)
  assert [higher.state(v) for v in (0.5, 1, 3, None)] == ['ok', 'warn', 'bad', None]
  lower = Bands(on='last', warn=0.15, bad=0.10, worse='lower')
  assert [lower.state(v) for v in (0.3, 0.12, 0.05)] == ['ok', 'warn', 'bad']


def test_inherited_metrics_bind_to_each_process():
  from tribulnation.engine.manager.metrics_tasks import resolver
  from tribulnation.engine.metrics import Histogram
  from tribulnation.engine.process import BaseParams, Process

  class Base(Process[BaseParams], name='m-base'):
    edge = Histogram('ratio', range=(0, 1))
    """Edge of a fill."""

  class MakerA(Base, name='m-maker-a'):
    pass

  metric = MakerA.members.metrics['edge']
  assert metric.id == 'm-maker-a:edge' and MakerA.edge is metric
  assert Base.members.metrics['edge'].id == 'm-base:edge'
  data = resolver(lambda: {'m-maker-a': MakerA})('m-maker-a:edge')
  assert data is not None and data['bounds'] and data['explain']['text'] == 'Edge of a fill.'


def test_bands_abs():
  bands = Bands(on='last', warn=100, bad=500, abs=True)
  assert [bands.state(v) for v in (-50, -200, 600, -600)] == ['ok', 'warn', 'bad', 'bad']


class RangeParams(BaseParams):
  race_lo: float = -0.05
  race_hi: float = 0.1
  floor: float = 2.0
  poll: float = 7.0


Reason = Literal['warmup', 'hedge_gate', 'other']


class Racer(Process[RangeParams], name='racer'):
  race = Histogram('s', range=lambda p: (p.race_lo, p.race_hi))
  """Venue fill time minus our cancel time."""

  edge = Histogram(
    'bps',
    range=(-20, 40),
    bands=Bands(on='p50', warn=lambda p: p.floor + 1, bad=lambda p: p.floor, worse='lower'),
  )
  """Edge per fill."""

  level = Gauge('count', every=lambda p: p.poll)
  """A polled level."""

  pauses = Counter('count', extra=('reason', Reason))
  """Pauses by reason."""

  async def run(self): ...


def racer(id: str = 'btc', **params: Any) -> Racer:
  r = Racer.__new__(Racer)
  r.binding = cast(Any, SimpleNamespace(id=id))
  r.params = RangeParams(**params)
  return r


def test_per_instance_values_resolve_from_params():
  registry.reset()
  registry.take()
  a, b = racer(), racer('eth', race_lo=-0.5, race_hi=2.0, floor=5, poll=3)
  for r in (a, b):
    r.race.observe(0.05)
    r.edge.observe(4)
    r.level.set(1)
  data = Racer.race.definition()
  assert data['range'] is None and data['bounds'] is None and data['per_instance']
  assert Racer.edge.definition()['bands']['warn'] is None
  rows = [r for r in registry.take() if r[1].startswith('racer:')]
  races = sorted(r[14] for r in rows if r[1] == 'racer:race')
  assert races == ['-0.05,0.1', '-0.5,2.0']  # the range is part of the series key
  edges = [r[15] for r in rows if r[1] == 'racer:edge']
  assert {(m['warn'], m['bad']) for m in edges} == {(3.0, 2.0), (6.0, 5.0)}
  assert sorted(r[15]['every'] for r in rows if r[1] == 'racer:level') == [3.0, 7.0]
  assert a.race.res.bounds[0] == -0.05 and len(a.race.res.bounds) == 61


def test_extra_label_maps_unknown_values_to_other():
  registry.reset()
  registry.take()
  r = racer()
  r.pauses.inc(reason='warmup')
  r.pauses.inc(reason='hedge_gate')
  r.pauses.inc(reason='nope')
  r.pauses.inc()  # missing the extra key: dropped
  rows = registry.take()
  got = {row[13]: row[8] for row in rows if row[1] == 'racer:pauses'}
  assert got == {'warmup': 1, 'hedge_gate': 1, 'other': 1}
  assert [row[8] for row in rows if row[1] == 'metrics.dropped'] == [1]
  assert Racer.pauses.definition()['extra'] == {
    'name': 'reason',
    'values': ['hedge_gate', 'other', 'warmup'],
  }


def test_extra_without_other_drops_unknown_values():
  registry.reset()
  registry.take()
  c = Counter('count', name='t.x', extra=('reason', Literal['a']))
  c.of('p/a').inc(reason='b')
  assert [r[1] for r in registry.take()] == ['metrics.dropped']


def test_metric_is_a_data_descriptor():
  r = racer()
  with pytest.raises(AttributeError, match='declaration'):
    r.pauses = 3  # type: ignore[misc]
  assert r.pauses is r.pauses


def test_annotated_metric_is_rejected():
  with pytest.raises(MetricError, match='annotation'):

    class Annotated(Process[BaseParams], name='annotated-metric'):
      ticks: Counter = Counter('count')

      async def run(self): ...


@pytest.mark.parametrize(
  ('kwargs', 'message'),
  [
    ({'extra': ('reason', str)}, 'Literal'),
    ({'extra': ('market', Literal['a'])}, 'extra label'),
    ({'extra': 'reason'}, 'extra must be'),
    ({'every': 0}, 'every'),
    ({'cap': 0}, 'cap'),
  ],
)
def test_validation_of_new_fields(kwargs: dict[str, Any], message: str):
  with pytest.raises(MetricError, match=message):
    Counter('count', name='c', **kwargs)


def test_guide_bad_only_bands():
  """A fill-edge histogram that declares a bad threshold only."""
  floor = lambda p: 2.0
  edge = Histogram('bps', range=(-20, 40), bands=Bands(on='p50', worse='lower', bad=floor), name='fill_edge')
  assert edge.resolve(None).meta == {'bad': 2.0}
  assert edge.bands is not None
  assert edge.bands.state(1.0, bad=2.0) == 'bad'
  assert edge.bands.state(2.5, bad=2.0) == 'ok'
  static = Bands(on='p99', bad=1.0)
  assert static.state(0.5) == 'ok' and static.state(1.0) == 'bad'


def test_subclass_overrides_a_metric_by_name():
  """`x = None` removes an inherited metric; a State over a metric is a clash."""
  from tribulnation.engine import State
  from tribulnation.engine.metrics import Gauge, MetricError

  class A(Process[BaseParams]):
    x = Gauge('count')
    y = Gauge('count')

  class B(A):
    y = None

  assert list(B.members.metrics) == ['x']
  assert vars(B).get('y') is None
  with pytest.raises(MetricError, match='both a metric'):
    class C(A):
      x = State[int](0)


def test_plain_method_over_a_loop_keeps_the_loop():
  """A plain method over an inherited `@Process.loop` (calling `super()`) leaves the loop registered."""

  class Base(Process[BaseParams]):
    @Process.loop(every=1.0)
    async def tick(self): ...

  class Child(Base):
    async def tick(self):
      await super().tick()

  assert list(Child.members.loops) == ['tick']
