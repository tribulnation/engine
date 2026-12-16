"""Engine task management API client."""

from collections.abc import Mapping
from dataclasses import dataclass

import pydantic
from typed_core import HttpClient

from tribulnation.engine.manager import TaskData

task_adapter = pydantic.TypeAdapter(TaskData)
tasks_adapter = pydantic.TypeAdapter(list[TaskData])


@dataclass
class TaskClient:
  """Programmatic access to the engine's task management API.

  Control actions are attributed to `actor` in the task's log.
  """

  url: str
  """Engine HTTP base URL, e.g. `http://localhost:3121`."""
  http: HttpClient
  actor: str = 'api'

  async def __aenter__(self):
    await self.http.__aenter__()
    return self

  async def __aexit__(self, exc_type, exc_value, traceback):
    await self.http.__aexit__(exc_type, exc_value, traceback)

  async def list(self) -> list[TaskData]:
    """Active tasks."""
    r = await self.http.request('GET', f'{self.url}/api/tasks')
    r.raise_for_status()
    return tasks_adapter.validate_json(r.text)

  async def get(self, process: str, id: str) -> TaskData:
    """A task, live or from history."""
    r = await self.http.request('GET', f'{self.url}/api/task/{process}/{id}')
    r.raise_for_status()
    return task_adapter.validate_json(r.text)

  async def start(
    self, process: str, id: str, params: Mapping[str, object] | None = None
  ) -> TaskData:
    """Start a task with raw params, validated by the engine."""
    r = await self.http.request(
      'POST',
      f'{self.url}/api/task/{process}/{id}',
      json={'params': dict(params or {})},
      params={'actor': self.actor},
    )
    r.raise_for_status()
    return task_adapter.validate_json(r.text)

  async def restart(
    self, process: str, id: str, params: Mapping[str, object] | None = None
  ) -> TaskData:
    """Restart a task, with new params or its current ones."""
    r = await self.http.request(
      'POST',
      f'{self.url}/api/task/{process}/{id}/restart',
      json={'params': None if params is None else dict(params)},
      params={'actor': self.actor},
    )
    r.raise_for_status()
    return task_adapter.validate_json(r.text)

  async def stop(self, process: str, id: str, *, purge: bool = False):
    """Stop a task; `purge` also deletes its history."""
    r = await self.http.request(
      'DELETE',
      f'{self.url}/api/task/{process}/{id}',
      params={'actor': self.actor, 'purge': purge},
    )
    r.raise_for_status()
