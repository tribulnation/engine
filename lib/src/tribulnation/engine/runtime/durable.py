"""Durable States' stored values: where they're kept, and restoring one at the start of an attempt (docs: concepts/processes.md#durable-states)."""

from typing_extensions import Any, Protocol, TypeVar, get_args
from functools import cache
import logging

import pydantic

from tribulnation.engine.process import State

T = TypeVar('T')

logger = logging.getLogger(__name__)

StateKey = tuple[str, str, str]
"""A State of a task: `(process, id, name)`."""


class DurableValues(Protocol):
  """Where durable States keep their values, as JSON (docs: concepts/processes.md#durable-states)."""

  def get(self, key: StateKey, /) -> str | None:
    """The stored value, if any."""
    ...

  def __setitem__(self, key: StateKey, value: str, /):
    """Store a value, committed before returning."""
    ...

  def __delitem__(self, key: StateKey, /):
    """Remove a stored value."""
    ...


@cache
def adapter(state: State[T, Any], /) -> pydantic.TypeAdapter[T]:
  """JSON codec and validator of a durable State's type `T`, checked when its class was defined."""
  return pydantic.TypeAdapter[T](get_args(getattr(state, '__orig_class__', None))[0])


def stored(state: State[T, Any], key: StateKey, values: DurableValues, /) -> T:
  """A durable State's stored value, or its default if none.

  A stored value that no longer validates against the State's type is removed,
  with a warning, and the default is used.
  """
  if (raw := values.get(key)) is None:
    return state.default
  try:
    return adapter(state).validate_json(raw)
  except pydantic.ValidationError as exc:
    logger.warning(
      'durable State %r: dropped the stored value, which no longer validates: %s',
      state.name,
      exc,
    )
    del values[key]
    return state.default
