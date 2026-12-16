"""The `stacks.status` gauge: stacks per status, set on every change and removal."""

from dataclasses import dataclass, field
from typing_extensions import Any, cast, get_args

import pytest

from tribulnation.engine.manager.metrics_stacks import StackMetrics
from tribulnation.engine.metrics import registry
from tribulnation.engine.metrics.builtin import (
  STACKS_STATUS,
  StackStatusLabel,
  group_of,
)
from tribulnation.engine.stacks.model import StackSpec, StackState, StackStatus

import test_stacks
from test_stacks import Fixture, apply

api = test_stacks.api
"""The manager and HTTP client fixture."""


@dataclass
class FakeStacks:
  """The parts of `Stacks` the gauge follows."""

  states: dict[str, StackState] = field(default_factory=dict)
  handlers: list[Any] = field(default_factory=list)
  removed_handlers: list[Any] = field(default_factory=list)

  def set(self, name: str, status: StackStatus):
    state = StackState(spec=StackSpec(name=name), status=status)
    self.states[name] = state
    for handler in self.handlers:
      handler(state)

  def remove(self, name: str):
    del self.states[name]
    for handler in self.removed_handlers:
      handler(name)


def counts() -> dict[str, float]:
  """The last value of `stacks.status` per status, from one flush."""
  return {r[13]: r[11] for r in registry.take() if r[1] == 'stacks.status'}


def test_the_label_is_every_stack_status_and_the_group_is_engine():
  assert get_args(StackStatusLabel) == get_args(StackStatus)
  assert STACKS_STATUS.scope == 'process'
  assert group_of(STACKS_STATUS) == 'engine'


def test_the_gauge_counts_stacks_per_status_with_zeros():
  registry.reset()
  registry.take()
  stacks = FakeStacks()
  stacks.set('btc', 'applied')
  metrics = StackMetrics(cast(Any, stacks))

  metrics.open()
  assert counts() == {s: (1 if s == 'applied' else 0) for s in get_args(StackStatus)}

  stacks.set('eth', 'paused')
  stacks.set('sol', 'paused')
  stacks.set('btc', 'detached')
  found = counts()
  assert (found['paused'], found['detached'], found['applied']) == (2, 1, 0)

  stacks.remove('sol')
  assert counts()['paused'] == 1

  metrics.close()
  assert stacks.handlers == [] and stacks.removed_handlers == []


@pytest.mark.asyncio
async def test_the_manager_counts_its_stacks(api: Fixture):
  manager, client = api
  registry.take()

  await apply(client, 'eth', {'tasks': [{'process': 'st-feed', 'id': 'eth'}]})
  assert counts()['applied'] == 1

  removal = (await client.delete('/api/stacks/eth')).json()['plan']
  await client.delete('/api/stacks/eth', params={'confirm': removal['token']})
  found = counts()
  assert found['applied'] == 0 and sum(found.values()) == 0
