"""Planning without a runtime: steps, layers, errors, warnings and tokens."""

from datetime import datetime, timezone
from typing_extensions import Any

from tribulnation.engine.process import (
  BaseParams,
  Handle,
  Process,
  Status,
  TaskInfo,
  params_model,
)
from tribulnation.engine.stacks.checks import Findings
from tribulnation.engine.stacks.drift import drift, paused_drift
from tribulnation.engine.stacks.model import DesiredTask, StackSpec
from tribulnation.engine.stacks.planning import Draft, draft, finish


class Source(Process[BaseParams], name='pl-source'):
  """Auto-startable."""


class SinkParams(BaseParams):
  """Which source to read."""

  source: str = 'a'


class Sink(Process[SinkParams], name='pl-sink'):
  """Requires a source."""

  @Handle.require(Source)
  def src(self) -> str:
    return self.params.source


class Watcher(Process[BaseParams], name='pl-watcher'):
  """Requires the sink `a`."""

  @Handle.require(Sink)
  def sink(self) -> str:
    return 'a'


class StrictParams(BaseParams):
  """No default: not auto-startable."""

  market: str


class Strict(Process[StrictParams], name='pl-strict'):
  """Can't be auto-started."""


class Extra(Process[BaseParams], name='pl-extra'):
  """Optionally requires a source and a strict task."""

  @Handle.require(Source, optional=True)
  def src(self) -> str:
    return 'opt'

  @Handle.require(Strict, optional=True)
  def strict(self) -> str:
    return 'x'


PROCESSES: dict[str, type[Process[Any]]] = {
  p.name: p for p in (Source, Sink, Watcher, Strict, Extra)
}


def info(
  process: type[Process[Any]], id: str, status: Status = 'running', **params: Any
) -> TaskInfo:
  """A live task."""
  return TaskInfo(
    process=process.name,
    id=id,
    params=params_model(process)(**params),
    status=status,
    attempt=1,
    stop_reason=None,
    error=None,
    traceback=None,
    started_at=datetime.now(timezone.utc),
    stopped_at=None,
  )


def spec(*tasks: tuple[str, str, dict[str, Any]]) -> StackSpec:
  """A stack named `s`."""
  return StackSpec(
    name='s',
    tasks=tuple(DesiredTask(process=p, id=i, params=params) for p, i, params in tasks),
  )


def test_stop_cascading_to_a_task_outside_the_plan_is_a_warning():
  stored = spec(('pl-source', 'a', {}), ('pl-sink', 'a', {}))
  live = [info(Source, 'a'), info(Sink, 'a'), info(Watcher, 'w')]

  result = draft(
    spec(),
    previous=stored,
    processes=PROCESSES,
    live=live,
    members={'pl-source/a': 's', 'pl-sink/a': 's'},
  )

  assert [(s.action, s.key) for s in result.steps] == [
    ('stop', 'pl-sink/a'),
    ('stop', 'pl-source/a'),
  ]
  assert result.steps[1].disrupts == ('pl-sink/a', 'pl-watcher/w')
  assert result.findings.errors == []
  assert [(f.id, f.data['stops']) for f in result.findings.warnings] == [
    ('engine.stop-cascades', ['pl-watcher/w']),
    ('engine.stop-cascades', ['pl-watcher/w']),
  ]
  assert not finish(result, spec()).blocked


def test_a_desired_task_requiring_one_the_plan_stops_is_blocked():
  stored = spec(('pl-source', 'b', {}))
  wanted = spec(('pl-sink', 'x', {'source': 'b'}))

  result = draft(
    wanted,
    previous=stored,
    processes=PROCESSES,
    live=[info(Source, 'b')],
    members={'pl-source/b': 's'},
  )

  assert [f.id for f in result.findings.errors] == ['engine.requires-stopped']
  assert finish(result, wanted).blocked


def test_the_token_ignores_finding_messages_but_not_their_ids_or_kind():
  base = draft(spec(), previous=None, processes=PROCESSES, live=[], members={})

  def token(*, error: str | None = None, warning: str | None = None) -> str:
    findings = Findings()
    if error is not None:
      findings.error('thing', error)
    if warning is not None:
      findings.warn('thing', warning)
    result = Draft(steps=base.steps, findings=findings, desired=base.desired)
    return finish(result, spec()).token

  assert token(warning='collateral 10') == token(warning='collateral 11')
  assert token(error='collateral 10') == token(error='collateral 11')
  assert token() != token(warning='m')
  assert token(warning='m') != token(error='m')


def test_a_plan_is_blocked_by_errors_only():
  base = draft(spec(), previous=None, processes=PROCESSES, live=[], members={})
  findings = Findings()
  findings.warn('thing', 'just so you know')
  warned = finish(Draft(steps=(), findings=findings, desired=()), spec())
  assert not warned.blocked
  assert [f.id for f in warned.warnings] == ['engine.thing']
  assert warned.errors == ()

  findings.error('other', 'no')
  blocked = finish(Draft(steps=base.steps, findings=findings, desired=()), spec())
  assert blocked.blocked
  assert [f.id for f in blocked.errors] == ['engine.other']


def test_drift_kinds():
  wanted = spec(
    ('pl-source', 'a', {}),
    ('pl-source', 'b', {}),
    ('pl-sink', 'a', {'source': 'a'}),
    ('pl-sink', 'b', {}),
    ('pl-source', 'gone', {}),
  )
  live = {
    'pl-source/a': info(Source, 'a', 'error'),
    'pl-source/b': info(Source, 'b', 'stopped'),
    'pl-sink/a': info(Sink, 'a', 'waiting', source='z'),
    'pl-sink/b': info(Sink, 'b', 'starting'),
  }

  found = drift(wanted, live, PROCESSES, restarting={'pl-source/gone'})

  assert [(d.key, d.kind) for d in found] == [
    ('pl-source/a', 'failed'),
    ('pl-source/b', 'stopped'),
    ('pl-sink/a', 'params'),
  ]
  assert found[2].diff['source'].before == 'z'


def test_a_paused_stack_drifts_by_each_task_that_runs():
  paused = spec(
    ('pl-source', 'a', {}),
    ('pl-source', 'b', {}),
    ('pl-source', 'c', {}),
    ('pl-sink', 'a', {}),
    ('pl-sink', 'b', {}),
    ('pl-source', 'gone', {}),
  )
  live = {
    'pl-source/a': info(Source, 'a'),
    'pl-source/b': info(Source, 'b', 'stopped'),
    'pl-source/c': info(Source, 'c', 'error'),
    'pl-sink/a': info(Sink, 'a', 'waiting'),
    'pl-sink/b': info(Sink, 'b', 'stopping'),
  }

  found = paused_drift(paused, live, restarting={'pl-source/a'})
  assert [(d.key, d.kind) for d in found] == [('pl-sink/a', 'running')]
  assert paused_drift(paused, live)[0].key == 'pl-source/a'


def test_an_optional_requirement_that_can_be_auto_started_is_a_warning():
  result = draft(
    spec(('pl-extra', 'e', {})), previous=None, processes=PROCESSES, live=[], members={}
  )

  assert result.findings.errors == []
  [finding] = result.findings.warnings
  assert finding.id == 'engine.auto-start'
  assert finding.data == {
    'key': 'pl-extra/e',
    'target': 'pl-source/opt',
    'optional': True,
  }
  assert 'optionally' in finding.message


def test_a_stopped_requirement_in_another_stack_is_a_warning_not_an_auto_start():
  result = draft(
    spec(('pl-extra', 'e', {})),
    previous=None,
    processes=PROCESSES,
    live=[],
    members={'pl-source/opt': 'infra'},
  )

  assert result.findings.errors == []
  [finding] = result.findings.warnings
  assert finding.id == 'engine.requires-other-stack'
  assert finding.data == {
    'key': 'pl-extra/e',
    'target': 'pl-source/opt',
    'stack': 'infra',
  }
  assert finding.message.endswith('apply or resume infra first')
