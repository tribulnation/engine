"""Pause planning without a runtime: every active task stops, dependents first."""

from tribulnation.engine.stacks.pause import pause_draft
from tribulnation.engine.stacks.planning import Draft, finish

from test_stack_planning import PROCESSES, Sink, Source, Watcher, info, spec

THREE = spec(('pl-source', 'a', {}), ('pl-sink', 'a', {}), ('pl-watcher', 'w', {}))
"""Three layers: the source (0), the sink requiring it (1), the watcher (2)."""
MEMBERS = {'pl-source/a': 's', 'pl-sink/a': 's', 'pl-watcher/w': 's'}


def ids(result: Draft) -> list[str]:
  """The ids of a draft's errors and warnings."""
  return [f.id for f in (*result.findings.errors, *result.findings.warnings)]


def test_pause_stops_every_task_dependents_first_and_keeps_none():
  live = [info(Source, 'a'), info(Sink, 'a'), info(Watcher, 'w')]

  result = pause_draft(THREE, processes=PROCESSES, live=live)

  assert [(s.action, s.key, s.layer) for s in result.steps] == [
    ('stop', 'pl-watcher/w', -1),
    ('stop', 'pl-sink/a', -1),
    ('stop', 'pl-source/a', -1),
  ]
  assert result.steps[1].disrupts == ('pl-watcher/w',)
  assert result.steps[2].disrupts == ('pl-sink/a', 'pl-watcher/w')
  assert result.desired == ()
  assert ids(result) == []


def test_pause_skips_stopped_tasks():
  live = [info(Source, 'a', 'stopped'), info(Sink, 'a'), info(Watcher, 'w', 'error')]

  result = pause_draft(THREE, processes=PROCESSES, live=live)

  assert [s.key for s in result.steps] == ['pl-sink/a']
  assert ids(result) == []


def test_a_stack_of_independent_tasks_stops_them_all():
  one = spec(('pl-source', 'a', {}), ('pl-source', 'b', {}))
  live = [info(Source, 'a'), info(Source, 'b')]

  result = pause_draft(one, processes=PROCESSES, live=live)

  assert [s.key for s in result.steps] == ['pl-source/a', 'pl-source/b']


def test_a_stack_with_nothing_running_stops_nothing():
  result = pause_draft(THREE, processes=PROCESSES, live=[])

  assert result.steps == ()
  assert ids(result) == []


def test_a_task_whose_process_does_not_check_out_is_still_stopped_if_it_runs():
  odd = spec(('pl-source', 'a', {}), ('pl-sink', 'a', {}), ('nope', 'x', {}))
  live = [info(Source, 'a'), info(Sink, 'a')]

  result = pause_draft(odd, processes=PROCESSES, live=live)

  assert [s.key for s in result.steps] == ['pl-sink/a', 'pl-source/a']
  assert result.findings.errors == []


def test_a_pause_while_busy_warns_and_its_token_differs_from_a_plain_plan():
  live = [info(Source, 'a'), info(Sink, 'a'), info(Watcher, 'w')]
  calm = pause_draft(THREE, processes=PROCESSES, live=live)
  busy = pause_draft(THREE, processes=PROCESSES, live=live, busy=True)

  assert 'engine.busy' in ids(busy)
  assert busy.findings.errors == []
  paused = finish(calm, THREE, pause=True)
  assert paused.pause is True
  assert not paused.blocked
  busy_plan = finish(busy, THREE, pause=True)
  assert [w.id for w in busy_plan.warnings] == ['engine.busy']
  assert not busy_plan.blocked
  assert paused.token != busy_plan.token
  assert paused.token != finish(calm, THREE).token
