"""The control plane as seen by one actor, with attribution (docs: reference/http-api.md#control-actions)."""

from typing_extensions import TYPE_CHECKING, Any, Literal, Mapping, TypeVar
from dataclasses import dataclass
from datetime import datetime

from tribulnation.engine.process import (
  BaseParams,
  Process,
  TaskInfo,
  params_model,
  validate_params,
)

if TYPE_CHECKING:
  from .runtime import Runtime

ParamsT = TypeVar('ParamsT', bound=BaseParams)

Action = Literal['start', 'auto-start', 'stop', 'auto-stop', 'restart']


@dataclass(frozen=True, kw_only=True)
class ControlAction:
  """One attributed control action, e.g. `stop dydx-maker/solana by strategy-manager/main`."""

  action: Action
  key: str
  """Target task, as `process/id`."""
  actor: str
  """A task key, `api`, `cli` or `runtime`."""
  ts: datetime
  cause: str | None = None
  """For a stop cascaded from an explicit stop: the required task, as `process/id`,
  whose stop it was part of."""

  def __str__(self) -> str:
    text = f'{self.action} {self.key} by {self.actor}'
    return text if self.cause is None else f'{text} (requires {self.cause})'


@dataclass(frozen=True)
class LocalTasks:
  """`Tasks` for one actor: every action goes through the runtime, attributed."""

  runtime: 'Runtime'
  actor: str

  async def start(
    self, process: type[Process[ParamsT]], id: str, params: ParamsT, /
  ) -> TaskInfo[ParamsT]:
    """Start a task, auto-starting the dependencies it can."""
    return await self.runtime.start(process, id, params, actor=self.actor)

  async def stop(self, process: type[Process[Any]], id: str, /):
    """Stop every task that requires a task, then the task itself."""
    await self.runtime.stop(process, id, actor=self.actor)

  async def restart(
    self,
    process: type[Process[ParamsT]],
    id: str,
    params: ParamsT | None = None,
    /,
  ) -> TaskInfo[ParamsT]:
    """Stop and start a task, with new params or its current ones."""
    return await self.runtime.restart(process, id, params, actor=self.actor)

  def get(
    self, process: type[Process[ParamsT]], id: str, /
  ) -> TaskInfo[ParamsT] | None:
    """Lifecycle snapshot of a task, if it exists."""
    return self.runtime.get(process, id)

  def list(self) -> list[TaskInfo]:
    """Lifecycle snapshots of every task."""
    return self.runtime.list()


def coerce_params(
  process: type[Process[ParamsT]], params: BaseParams | Mapping[str, Any] | None, /
) -> ParamsT:
  """Validate params against the process's model, checking an instance's type.

  Raises:
    TypeError: if given a model of another type.
    pydantic.ValidationError: if raw fields don't validate or a key is unknown.
  """
  model = params_model(process)
  if params is None:
    return model.model_validate({})
  if isinstance(params, BaseParams):
    if not isinstance(params, model):
      raise TypeError(
        f'{process.__name__} takes {model.__name__}, not {type(params).__name__}'
      )
    return params
  return validate_params(process, params)
