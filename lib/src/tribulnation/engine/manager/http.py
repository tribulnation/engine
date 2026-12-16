"""HTTP mapping of control-plane and market errors, and task targets, shared by the routes."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress

import pydantic
from fastapi import HTTPException
from pydantic_core import to_jsonable_python
from typing_extensions import Any

from tribulnation.engine.process import (
  AlreadyRunning,
  ControlError,
  DependencyCycle,
  ParamsConflict,
  PlacementConflict,
  Process,
  TaskInfo,
  UnmetDependency,
)
from tribulnation.engine.runtime.graph import resolve_targets

from .wire import TaskTarget


@contextmanager
def control_errors() -> Iterator[None]:
  """Map control-plane errors to HTTP errors."""
  try:
    yield
  except KeyError as exc:
    raise HTTPException(status_code=404, detail=str(exc)) from exc
  except UnmetDependency as exc:
    detail = {'message': str(exc), 'missing': exc.missing}
    raise HTTPException(status_code=409, detail=detail) from exc
  except ParamsConflict as exc:
    detail = {
      'message': str(exc),
      'key': exc.key,
      'running': to_jsonable_python(exc.running),
      'requested': to_jsonable_python(exc.requested),
    }
    raise HTTPException(status_code=409, detail=detail) from exc
  except PlacementConflict as exc:
    detail = {'message': str(exc), 'workers': exc.workers}
    raise HTTPException(status_code=409, detail=detail) from exc
  except AlreadyRunning as exc:
    raise HTTPException(status_code=409, detail=str(exc)) from exc
  except DependencyCycle as exc:
    detail = {'message': str(exc), 'cycle': exc.cycle}
    raise HTTPException(status_code=422, detail=detail) from exc
  except ControlError as exc:
    raise HTTPException(status_code=409, detail=str(exc)) from exc
  except pydantic.ValidationError as exc:
    detail = exc.errors(include_url=False, include_context=False)
    raise HTTPException(status_code=422, detail=detail) from exc
  except TypeError as exc:
    raise HTTPException(status_code=422, detail=str(exc)) from exc


@contextmanager
def market_errors() -> Iterator[None]:
  """Map market listing errors to HTTP errors; an unreachable catalogue is a 503."""
  try:
    yield
  except OSError as exc:
    detail = f'Catalogue unavailable: {exc}'
    raise HTTPException(status_code=503, detail=detail) from exc


def task_targets(
  process: type[Process[Any]] | None, info: TaskInfo
) -> list[TaskTarget] | None:
  """The tasks a task's requirements point to, from its params and id, as planning resolves them.

  Targets depend only on the task's params and id, so they are fixed for the
  life of the task record (docs: internals/task-lifecycle.md#from-a-request-to-a-plan); this needs no
  runtime attempt and works the same with workers. None (the field left out)
  for a process without requirements, or when a key function fails: the
  task's start reports that.
  """
  if process is not None and process.members.requirements:
    with suppress(TypeError, ValueError, AttributeError, KeyError, ControlError):
      targets = resolve_targets(process, info.id, info.params)
      return [
        TaskTarget(
          requirement=t.requirement.name, id=t.key.id, key=f'{t.key.process}/{t.key.id}'
        )
        for t in targets.values()
      ]
