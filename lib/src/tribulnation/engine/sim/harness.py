"""Run an engine config's processes and tasks in-process on the simulated venue, for scenario tests."""

from typing_extensions import Any, AsyncIterator, Callable
from contextlib import asynccontextmanager
from contextvars import copy_context
from dataclasses import dataclass
from pathlib import Path
import asyncio
import copy
import logging
import sys
import tomllib

from tribulnation.engine.config import EngineConfig
from tribulnation.engine.manager.loader import load_process
from tribulnation.engine.process import Process, Status
from tribulnation.engine.runtime import Attempt, Key, Runtime, enter_attempt
from tribulnation.engine.runtime.logging import log_in
from tribulnation.engine.runtime.stopping import stop_task

from .checks import Recorder
from .config import sim_config
from .simulator import SimMarkets

log = logging.getLogger(__name__)
Overrides = Callable[[dict[str, Any]], dict[str, Any]]
"""Changes the loaded TOML (params, tasks, `[sim]`, faults) before it is validated."""


@dataclass(eq=False)
class Run:
  """A running simulation: the venue, the runtime with the config's tasks, and a recorder."""

  sim: SimMarkets
  runtime: Runtime
  recorder: Recorder
  config: EngineConfig

  async def until(
    self,
    condition: Callable[[], bool],
    /,
    *,
    timeout: float = 10.0,
    interval: float = 0.05,
  ):
    """Wait until `condition()` holds; a `LookupError` (no attempt yet) counts as not yet.

    Raises:
      TimeoutError: It didn't within `timeout` seconds.
    """
    try:
      async with asyncio.timeout(timeout):
        while not holds(condition):
          await asyncio.sleep(interval)
    except TimeoutError:
      raise TimeoutError(f'condition not met within {timeout}s') from None

  def process(self, name: str, /) -> type[Process[Any]]:
    """A registered process by name."""
    return self.runtime.process(name)

  def status(self, process: str, id: str, /) -> Status | None:
    """A task's status; `None` if it never started."""
    task = self.runtime.tasks.get(Key(process, id))
    return None if task is None else task.status

  def attempt(self, process: str, id: str, /) -> Attempt:
    """A task's current attempt.

    Raises:
      LookupError: The task has no attempt yet.
    """
    task = self.runtime.tasks.get(Key(process, id))
    if task is not None and task.attempt is not None:
      return task.attempt
    else:
      raise LookupError(f'{process}/{id} has no attempt')

  def state(self, process: str, id: str, name: str, /) -> Any:
    """A task's current State (or Derived) value, as its dependents read it.

    Raises:
      LookupError: The task has no attempt yet.
      KeyError: It has no State `name`.
    """
    return self.attempt(process, id).cells[name]()

  async def call(
    self, process: str, id: str, rpc: str, /, *args: Any, **kwargs: Any
  ) -> Any:
    """Call a running task's RPC as a dependent would, within the RPC's timeout.

    Raises:
      LookupError: The task isn't running.
      KeyError: It has no RPC `rpc`.
    """
    attempt = self.attempt(process, id)
    if attempt.task.status != 'running':
      raise LookupError(f'{process}/{id} is {attempt.task.status}')
    method = attempt.task.process.members.rpcs[rpc]
    context = copy_context()
    context.run(enter_attempt, attempt)
    job = asyncio.create_task(
      method.invoke(attempt.instance, *args, **kwargs),
      name=f'{attempt.label}.{rpc}',
      context=context,
    )
    async with asyncio.timeout(method.timeout):
      return await job

  async def kill(self, process: str, id: str, /, *, restart: bool = True):
    """End a task's attempt as a SIGKILL would: without its `shutdown()`; see `kill`.

    Args:
      restart: Start it again with the same params, as a supervisor would.
    """
    await kill(self.runtime, process, id, restart=restart)

  async def stop_all(self):
    """Stop every task in dependency order (with `shutdown()`), then take a last sample."""
    await self.runtime.shutdown()
    await self.recorder.stop()


async def kill(
  runtime: Runtime,
  process: str,
  id: str,
  /,
  *,
  restart: bool = True,
  actor: str = 'sim',
):
  """End a task's attempt as a SIGKILL would: without its `shutdown()`.

  Its orders keep resting and its leases and claims stay until they expire.
  Code in the run's own `finally` blocks still runs (in-process, the run is
  cancelled, not killed). The kill is logged in the attempt and recorded as a
  `restart` or a `stop` by `actor`, and dependents lose the task, as on any stop.

  Args:
    restart: Start it again with the same params, as a supervisor would.
    actor: Who killed it, for attribution.

  Raises:
    LookupError: The task has no attempt.
  """
  task = runtime.tasks.get(Key(process, id))
  if task is None or task.attempt is None:
    raise LookupError(f'{process}/{id} has no attempt')
  attempt = task.attempt

  async def skipped(reason: object):
    """Stands in for `shutdown()`."""

  log_in(attempt, log, logging.WARNING, 'killed by %s: shutdown() skipped', actor)
  object.__setattr__(attempt.instance, 'shutdown', skipped)
  if restart:
    await runtime.restart(task.process, id, actor=actor)
  else:
    runtime.events.record('stop', task, actor)
    await stop_task(runtime, task, 'requested')


def holds(condition: Callable[[], bool], /) -> bool:
  """`condition()`, false while it raises `LookupError` (a task without an attempt yet)."""
  try:
    return condition()
  except LookupError:
    return False


def load(path: Path | str, overrides: Overrides | None = None, /) -> dict[str, Any]:
  """The TOML at `path`, changed by `overrides`."""
  with open(path, 'rb') as f:
    data = tomllib.load(f)
  return data if overrides is None else overrides(copy.deepcopy(data))


def importable(path: Path | str, /):
  """Put the config's directory on `sys.path`, where its process targets resolve (`processes.maker:Maker`)."""
  root = str(Path(path).resolve().parent)
  if root not in sys.path:
    sys.path.insert(0, root)


@asynccontextmanager
async def simulate(
  path: Path | str,
  overrides: Overrides | None = None,
  /,
  *,
  waiting_timeout: float = 10.0,
  auto_stop_grace: float = 30.0,
  interval: float = 0.05,
) -> AsyncIterator[Run]:
  """Run the config at `path` on the simulated venue of its `[sim]` table.

  Loads `[engine] processes` like the manager, then starts every `[[tasks]]`
  entry in order (actor `config`). The recorder samples from before the first
  start. Leaving stops everything (with `shutdown()`), then the venue.

  Args:
    overrides: Changes the loaded TOML before validation, e.g. params or faults.
    waiting_timeout: Seconds an attempt may wait for its requirements.
    auto_stop_grace: Seconds before an unneeded auto-started task stops.
    interval: Seconds between recorder samples.
  """
  data = load(path, overrides)
  config = EngineConfig.model_validate(data)
  importable(path)
  async with SimMarkets(sim_config(data, source=str(path))) as sim:
    runtime = Runtime(
      sim, waiting_timeout=waiting_timeout, auto_stop_grace=auto_stop_grace
    )
    async with runtime:
      for target in config.processes:
        for process in load_process(target):
          runtime.register(process)
      recorder = Recorder(sim, interval=interval)
      recorder.start()
      run = Run(sim=sim, runtime=runtime, recorder=recorder, config=config)
      try:
        for task in config.tasks:
          await runtime.start(
            runtime.process(task.process), task.id, task.args, actor='config'
          )
        yield run
      finally:
        await run.stop_all()
