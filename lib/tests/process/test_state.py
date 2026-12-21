"""`StateCell.update`: set only a value that differs, and say whether it did."""

from typing_extensions import Any, Generic, TypeVar, cast
from dataclasses import dataclass
from decimal import Decimal
import asyncio

import pytest

from tribulnation.engine.process import BaseParams, Process, State
from tribulnation.engine.runtime import Key, Runtime
from tribulnation.engine.runtime.cells import LocalCell, attempt_cells


@dataclass(frozen=True)
class Point:
  """A value compared by `==`, not by identity."""

  x: int
  y: int


def cell(value: Any) -> LocalCell[Any]:
  """A State cell with a listener counting notifications in `cell.seen`."""
  c = LocalCell[Any](value)
  seen: list[Any] = []
  c.listeners.append(lambda: seen.append(c.value))
  setattr(c, 'seen', seen)
  return c


def test_update_sets_a_different_value_and_returns_true():
  c = cell(Point(1, 2))
  assert c.update(Point(1, 3)) is True
  assert c() == Point(1, 3)
  assert getattr(c, 'seen') == [Point(1, 3)]


def test_update_skips_an_equal_rebuild_that_set_would_publish():
  c = cell(Point(1, 2))
  before = c.updated_at
  assert c.update(Point(1, 2)) is False
  assert getattr(c, 'seen') == []
  assert c.updated_at == before
  c.set(Point(1, 2))
  assert getattr(c, 'seen') == [Point(1, 2)]


def test_update_compares_tuples_and_decimals_by_equality():
  c = cell((Decimal('1.0'), 'a'))
  assert c.update((Decimal('1.00'), 'a')) is False
  assert c.update((Decimal('1.00'), 'b')) is True
  assert getattr(c, 'seen') == [(Decimal('1.00'), 'b')]


def test_update_recomputes_derived_values_like_set():
  class Doubled(Process[BaseParams]):
    """A State and a Derived value of it."""

    x = State[int](1)

    @Process.derived
    def twice(self) -> int:
      return self.x() * 2

  cells = attempt_cells(
    {'x': Doubled.x, 'twice': Doubled.twice},
    process='doubled',
    key=Key('doubled', 'a'),
    durable={},
  )
  x = cells['x']
  assert isinstance(x, LocalCell)
  assert x.update(1) is False
  assert x.update(4) is True
  assert cells['twice']() == 8


def test_update_propagates_errors_from_equality():
  class Bad:
    """A value whose comparison fails."""

    def __eq__(self, other: object) -> bool:
      raise ValueError('no compare')

    __hash__ = object.__hash__

  c = cell(Bad())
  with pytest.raises(ValueError, match='no compare'):
    c.update(Bad())
  assert getattr(c, 'seen') == []


@pytest.mark.asyncio
async def test_update_through_the_owner_view():
  results: list[bool] = []

  class Owner(Process[BaseParams]):
    """Updates its State twice with equal values, then once with a new one."""

    orders = State[tuple[int, ...]](())

    async def run(self):
      results.append(self.orders.update((1, 2)))
      results.append(self.orders.update((1, 2)))
      results.append(self.orders.update((1, 2, 3)))
      await asyncio.Event().wait()

  async with Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05) as rt:
    await rt.start(Owner, 'a')
    async with asyncio.timeout(2):
      while len(results) < 3:
        await asyncio.sleep(0.005)
  assert results == [True, False, True]


def test_a_durable_state_needs_its_type():
  with pytest.raises(TypeError, match=r'durable State Untyped\.count needs its type'):

    class Untyped(Process[BaseParams]):
      """Declares a durable State without its type."""

      count = State(0, durable=True)


T = TypeVar('T')


def test_a_durable_state_of_a_type_variable_is_rejected():
  with pytest.raises(TypeError, match=r'durable State Base\.last needs its type'):

    class Base(Process[BaseParams], Generic[T]):
      """A generic base class: its durable State's type isn't known."""

      last = State[T](cast(T, None), durable=True)


def test_a_durable_state_of_a_generic_type_is_rejected():
  with pytest.raises(TypeError, match=r'durable State Base\.history needs its type'):

    class Base(Process[BaseParams], Generic[T]):
      """A generic base class: its durable State's item type isn't known."""

      history = State[list[T]]([], durable=True)


def test_a_durable_state_of_a_type_pydantic_cant_serialize_is_rejected():
  class Opaque:
    """No pydantic schema."""

  with pytest.raises(TypeError, match=r'durable State Holder\.value needs its type'):

    class Holder(Process[BaseParams]):
      """Declares a durable State of a type pydantic can't serialize."""

      value = State[Opaque](Opaque(), durable=True)
