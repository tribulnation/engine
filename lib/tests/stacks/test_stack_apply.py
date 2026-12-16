"""Applying a plan against a scripted control plane: order, readiness and failures."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing_extensions import Any
import asyncio

import pytest

from tribulnation.engine.process import AlreadyRunning, Status
from tribulnation.engine.stacks.apply import execute
from tribulnation.engine.stacks.model import Plan, PlanStep, StepAction


@dataclass
class Scripted:
  """A control plane whose tasks reach the status their script says."""

  outcome: dict[str, tuple[Status, str | None]] = field(default_factory=dict)
  """Status a started task settles in, by key; `running` if not listed."""
  refuse: set[str] = field(default_factory=set)
  """Keys whose start raises."""
  calls: list[tuple[str, str]] = field(default_factory=list)
  statuses: dict[str, tuple[Status, str | None]] = field(default_factory=dict)

  async def start(
    self, process: str, id: str, params: Mapping[str, Any], /, *, actor: str
  ) -> object:
    """Record the start and settle the task in its scripted status."""
    return self.launch('create', f'{process}/{id}')

  async def restart(
    self, process: str, id: str, params: Mapping[str, Any], /, *, actor: str
  ) -> object:
    """Record the restart and settle the task in its scripted status."""
    return self.launch('restart', f'{process}/{id}')

  def launch(self, action: str, key: str) -> object:
    """Record a start, refuse it if scripted, else settle it."""
    self.calls.append((action, key))
    if key in self.refuse:
      raise AlreadyRunning(f'{key} is running')
    self.statuses[key] = self.outcome.get(key, ('running', None))
    return None

  async def stop(self, process: str, id: str, /, *, actor: str):
    """Record the stop."""
    key = f'{process}/{id}'
    self.calls.append(('stop', key))
    self.statuses[key] = ('stopped', None)

  def status(self, process: str, id: str, /) -> tuple[Status, str | None] | None:
    """The scripted status."""
    return self.statuses.get(f'{process}/{id}')

  async def changed(self, timeout: float, /):
    """Nothing changes on its own: just wait."""
    await asyncio.sleep(min(timeout, 0.01))


def step(action: StepAction, key: str, layer: int) -> PlanStep:
  """A plan step on `key`."""
  process, id = key.split('/')
  return PlanStep(action=action, process=process, id=id, key=key, layer=layer)


PLAN = Plan(
  stack='s',
  token='t',
  steps=(
    step('stop', 'old/a', -1),
    step('create', 'feed/a', 0),
    step('unchanged', 'feed/b', 0),
    step('restart', 'hedger/a', 1),
    step('create', 'maker/a', 2),
  ),
)


@pytest.mark.asyncio
async def test_stops_first_then_layer_by_layer_skipping_unchanged():
  control = Scripted()

  result = await execute(PLAN, control, actor='stack:s by tester', ready_timeout=1)

  assert result.ok
  assert control.calls == [
    ('stop', 'old/a'),
    ('create', 'feed/a'),
    ('restart', 'hedger/a'),
    ('create', 'maker/a'),
  ]
  assert [(r.key, r.outcome) for r in result.steps] == [
    ('old/a', 'done'),
    ('feed/a', 'done'),
    ('hedger/a', 'done'),
    ('maker/a', 'done'),
  ]


@pytest.mark.asyncio
async def test_a_task_ending_in_error_fails_the_apply_and_skips_the_rest():
  control = Scripted(outcome={'hedger/a': ('error', 'RuntimeError: boom')})

  result = await execute(PLAN, control, actor='stack:s by tester', ready_timeout=1)

  assert not result.ok
  assert result.reason == (
    'restart hedger/a: ended as error before running: RuntimeError: boom'
  )
  assert [(r.key, r.outcome) for r in result.steps] == [
    ('old/a', 'done'),
    ('feed/a', 'done'),
    ('hedger/a', 'failed'),
    ('maker/a', 'skipped'),
  ]
  assert ('create', 'maker/a') not in control.calls


@pytest.mark.asyncio
async def test_a_refused_start_fails_the_apply():
  control = Scripted(refuse={'feed/a'})

  result = await execute(PLAN, control, actor='stack:s by tester', ready_timeout=1)

  assert not result.ok
  assert result.reason == 'create feed/a: AlreadyRunning: feed/a is running'
  assert [r.outcome for r in result.steps] == ['done', 'failed', 'skipped', 'skipped']


@pytest.mark.asyncio
async def test_a_task_not_running_in_time_fails_the_apply():
  control = Scripted(outcome={'maker/a': ('waiting', None)})

  result = await execute(PLAN, control, actor='stack:s by tester', ready_timeout=0.05)

  assert not result.ok
  assert result.reason == 'create maker/a: not running after 0.05s (still waiting)'
