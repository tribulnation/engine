"""Dashboard States: the `ui` flag and the runtime's State events."""

from decimal import Decimal
import asyncio

import pytest

from tribulnation.engine.process import BaseParams, Process, RestartPolicy, State
from tribulnation.engine.runtime import Runtime, StateUpdate

from conftest import Until

runs: dict[str, int] = {}
"""Runs so far, by task id."""


class Shown(Process[BaseParams]):
  """Sets one shown and one hidden State, then fails once to restart."""

  restart = RestartPolicy(on='error', max_attempts=2)
  price = State[Decimal](Decimal(0))
  book = State[dict[str, int]]({}, ui=False)

  async def run(self):
    self.price.set(Decimal('1.5'))
    self.book.set({'bids': 3})
    runs[self.id] = runs.get(self.id, 0) + 1
    if runs[self.id] == 1:
      raise RuntimeError('once')
    await asyncio.Event().wait()


def test_ui_defaults_to_true_and_can_opt_out():
  assert State[bool](False).ui is True
  assert State[bool](False).default is False
  assert Shown.book.ui is False
  assert Shown.price.ui is True


@pytest.mark.asyncio
async def test_only_ui_states_emit_with_resets_per_attempt(
  runtime: Runtime, until: Until
):
  updates: list[StateUpdate] = []
  runtime.events.state_handlers.append(updates.append)

  await runtime.start(Shown, 'a')
  await until(lambda: len(updates) == 4)

  assert [(u.attempt, u.name, u.value) for u in updates] == [
    (1, 'price', Decimal(0)),
    (1, 'price', Decimal('1.5')),
    (2, 'price', Decimal(0)),
    (2, 'price', Decimal('1.5')),
  ]
  assert {(u.process, u.id) for u in updates} == {('shown', 'a')}
  assert updates[1].updated_at >= updates[0].updated_at


@pytest.mark.asyncio
async def test_failing_state_handler_doesnt_break_the_set(
  runtime: Runtime, until: Until
):
  def fail(update: StateUpdate):
    raise ValueError('handler bug')

  runtime.events.state_handlers.append(fail)
  info = await runtime.start(Shown, 'b')
  await until(lambda: (runtime.get(Shown, 'b') or info).attempt == 2)
  await until(lambda: getattr(runtime.get(Shown, 'b'), 'status', None) == 'running')
