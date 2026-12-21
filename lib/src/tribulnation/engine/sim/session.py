"""`SimSession`: a `tn engine sim` run as generations over one venue (restart = stop, purge the config's modules, start again), and its routing to the current generation, to mounts, or to the down app meanwhile (`sim.dispatch`)."""

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
import asyncio
import importlib
import logging
import sys
from types import ModuleType

from starlette.types import ASGIApp, Receive, Scope, Send
from typing_extensions import Any, Literal, TypedDict

from tribulnation.engine.config import EngineConfig
from tribulnation.engine.manager import Manager, Store
from tribulnation.engine.manager.api import manager_api
from tribulnation.engine.manager.markets import sdk_accounts
from tribulnation.engine.runtime import Runtime, Task
from tribulnation.engine.runtime.stopping import request_stop
from tribulnation.engine.runtime.task import key_str

from .api import sim_router
from .config import sim_config
from .dispatch import Sockets, down_app
from .harness import importable, load
from .listings import SimCatalogue
from .panel import SimPanel
from .simulator import SimMarkets

STOP_DEADLINE = 30.0
"""Seconds a generation's tasks may take to stop before the restart goes on"""
log = logging.getLogger(__name__)


def sim_db(config: Path, /) -> Path:
  """The sim's database: beside its config, `<name>.sim.toml` and `<name>.toml` both keep `<name>.sim.db`; `[daemon] db` is never used."""
  return config.with_name(f'{config.stem.removesuffix(".sim")}.sim.db')


class Restarted(TypedDict):
  """A new generation started (the editor's `RestartData`)."""

  generation: int
  venue: Literal['kept', 'rebuilt']
  tasks: int
  """Active tasks after start."""
  abandoned: list[str]
  """Keys of the old generation's tasks still running after its stop: the venue was rebuilt away from them."""
  purged: int
  """Modules dropped from `sys.modules`."""
  changed: list[str]
  """Processes the caller says changed (display only)."""


@dataclass(eq=False)
class Generation:
  """One run of the config's processes over the venue: its runtime, panel, manager and API."""

  number: int
  runtime: Runtime
  panel: SimPanel
  manager: Manager
  app: ASGIApp
  sockets: Sockets = field(default_factory=Sockets)


class SimSession:
  """The sim run behind `tn engine sim`: a venue entered once and generations of the config over it.

  `restart` stops the current generation (every task's `shutdown()`), drops
  the modules loaded from the config's directory, and starts a fresh runtime,
  panel and manager over the same venue, rebuilt only when `[sim]` changed.
  As an ASGI app it serves `mounts` (by path prefix, e.g. the editor's), else
  the current generation's API, else a down app that keeps the health check,
  the task feed and the UI alive while no generation runs.

  Examples:
    ```python
    session = SimSession(Path('engine.sim.toml'))
    await session.open()
    await session.start()
    ...  # serve `session` with uvicorn, lifespan off
    await session.stop()
    await session.close()
    ```
  """

  def __init__(self, config: Path, /):
    self.config = config
    self.root = config.resolve().parent
    """The config's directory, whose modules a restart drops."""
    self.data: dict[str, Any] = {}
    """The config as last loaded."""
    self.venue: SimMarkets | None = None
    self.current: Generation | None = None
    self.number = 0
    """The current (or last) generation: 1 after start, +1 per successful restart."""
    self.lock = asyncio.Lock()
    self.mounts: dict[str, ASGIApp] = {}
    """Apps by path prefix, served before any generation, across restarts."""
    self.down = down_app()
    self.down_sockets = Sockets()

  @property
  def running(self) -> bool:
    """Whether a generation is up."""
    return self.current is not None

  async def open(self):
    """Load the config and enter its venue.

    Raises:
      ValueError: The config or its `[sim]` table is invalid.
    """
    self.data = load(self.config)
    self.venue = await entered(self.data, self.config)

  async def close(self):
    """Leave the venue."""
    if (venue := self.venue) is not None:
      self.venue = None
      await venue.__aexit__(None, None, None)

  async def start(self):
    """Start the first generation, as `tn engine sim` does: the panel, then the manager with the config's tasks.

    Raises:
      Exception: Whatever starting raised; no generation runs then.
    """
    async with self.lock:
      self.current = await self.enter(self.number + 1)
      self.number = self.current.number

  async def stop(self):
    """Stop the current generation, close every routed websocket and drop the config's modules."""
    async with self.lock:
      if (generation := self.current) is not None:
        self.current = None
        await self.retire(generation)
      await self.down_sockets.retire()
      purge(self.root)

  async def restart(
    self,
    *,
    fresh_venue: bool = False,
    changed: list[str] | None = None,
    stopped: Callable[[int, list[str]], None] | None = None,
  ) -> Restarted:
    """Stop the current generation, reload the config, drop its modules and start the next generation.

    Args:
      fresh_venue: Rebuild the venue even if `[sim]` didn't change.
      changed: Processes the caller changed, for the recorded control.
      stopped: Called once the old generation is down with the number of
        tasks it had and the keys of those still running (an abandoned run,
        an overrunning `shutdown()`, or a stop cut off by `STOP_DEADLINE`).
        Any such task makes the restart rebuild the venue, so it can't trade
        on the new generation's.

    Raises:
      Exception: Whatever starting raised: no generation runs (the down app
        serves) until a later restart succeeds.
    """
    changed = changed or []
    async with self.lock:
      old, self.current = self.current, None
      count, left = (0, []) if old is None else await self.retire(old)
      if stopped is not None:
        stopped(count, left)
      data = load(self.config)
      rebuild = (
        fresh_venue
        or bool(left)
        or self.venue is None
        or data.get('sim') != self.data.get('sim')
      )
      self.data = data
      if rebuild:
        await self.close()
        self.venue = await entered(data, self.config)
      purged = purge(self.root)
      generation = await self.enter(self.number + 1)
      self.current, self.number = generation, generation.number
      await self.down_sockets.retire()
      venue: Literal['kept', 'rebuilt'] = 'rebuilt' if rebuild else 'kept'
      detail = (
        f'apply: generation {generation.number}, {len(changed)} processes changed, '
        f'venue {venue}'
      )
      generation.panel.record('apply', None, detail, actor='editor')
      return Restarted(
        generation=generation.number,
        venue=venue,
        tasks=len(generation.manager.active()),
        abandoned=left,
        purged=purged,
        changed=changed,
      )

  async def enter(self, number: int, /) -> Generation:
    """Enter a generation: the panel before the manager, so the recorder samples before the config's tasks start."""
    if self.venue is None:
      raise RuntimeError('the sim has no venue: fix [sim] and apply again')
    config = EngineConfig.model_validate(self.data)
    importable(self.config)
    runtime = Runtime(self.venue)
    panel = SimPanel(
      self.venue, runtime, checks=self.venue.config.checks, source=str(self.config)
    )
    manager = Manager(
      runtime=runtime,
      store=Store(sim_db(self.config)),
      config=config,
      root=Path(self.config).resolve().parent,
    )
    await panel.__aenter__()
    try:
      await manager.__aenter__()
    except BaseException:
      await panel.__aexit__()
      raise
    markets = SimCatalogue(sdk_accounts(config.accounts), sim=self.venue.config)
    app = manager_api(manager, markets, sim=sim_router(panel))
    return Generation(number, runtime, panel, manager, app)

  async def retire(self, generation: Generation, /) -> tuple[int, list[str]]:
    """Close a generation's websockets, then stop its tasks (within `STOP_DEADLINE`) and its panel.

    Returns:
      The number of tasks it had, and the keys of those still running (see `lingering`).
    """
    await generation.sockets.retire()
    count = len(generation.manager.active())
    try:
      async with asyncio.timeout(STOP_DEADLINE):
        await generation.manager.__aexit__(None, None, None)
    except TimeoutError:
      log.warning(
        'generation %d: tasks still stopping after %ss',
        generation.number,
        STOP_DEADLINE,
      )
    except Exception:
      log.exception('generation %d: stopping failed', generation.number)
    finally:
      left = lingering(generation.runtime)
      await generation.panel.__aexit__()
    if left:
      log.error(
        'generation %d: %d task(s) still running after the stop: %s',
        generation.number,
        len(left),
        ', '.join(left),
      )
    return count, left

  async def __call__(self, scope: Scope, receive: Receive, send: Send):
    """Route a request: a mount by prefix, else the current generation, else the down app."""
    path: str = scope.get('path', '')
    mount = next(
      (app for p, app in self.mounts.items() if path == p or path.startswith(p + '/')),
      None,
    )
    generation = self.current
    if mount is not None:
      await mount(scope, receive, send)
    elif scope['type'] == 'websocket' and generation is not None:
      await generation.sockets.serve(generation.app, scope, receive, send)
    elif scope['type'] == 'websocket':
      await self.down_sockets.serve(self.down, scope, receive, send)
    elif scope['type'] == 'http':
      await (self.down if generation is None else generation.app)(scope, receive, send)


def lingering(runtime: Runtime, /) -> list[str]:
  """Keys of a stopped runtime's tasks still running, each asked to stop first.

  The runtime's shutdown may have left some: an abandoned run (it ignored
  cancellation past `stop_timeout`), an overrunning `shutdown()`, or, when
  `STOP_DEADLINE` cut the shutdown off, tasks of the lower layers never asked
  to stop at all.
  """
  tasks = list(runtime.tasks.values())
  for task in tasks:
    request_stop(runtime, task, 'shutdown')
  return [key_str(task.key) for task in tasks if running(task)]


def running(task: Task, /) -> bool:
  """Whether any of a task's code may still run: its supervisor, its latest run, or a late `shutdown()`."""
  attempt = task.attempt
  return any(
    job is not None and not job.done()
    for job in [
      task.supervisor,
      task.late_cleanup,
      None if attempt is None else attempt.run,
    ]
  )


async def entered(data: dict[str, Any], config: Path, /) -> SimMarkets:
  """The venue of a loaded config's `[sim]` table, entered (its clock runs)."""
  venue = SimMarkets(sim_config(data, source=str(config)))
  await venue.__aenter__()
  return venue


def purge(root: Path, /) -> int:
  """Drop every module loaded from under `root` (not from libraries installed below it) and its bytecode, so the next import reads the sources again; how many."""
  libraries = [Path(p).resolve() for p in sys.path if p and Path(p).resolve() != root]
  inside = [p for p in libraries if p.is_relative_to(root)]
  names = [
    name
    for name, module in list(sys.modules.items())
    if loaded_under(module, root, inside)
  ]
  for name in names:
    # Bytecode is checked by the source's mtime in seconds and its size: an edit
    # within the same second, of the same size, would import the old code.
    cached = getattr(sys.modules.pop(name), '__cached__', None)
    if isinstance(cached, str):
      with suppress(OSError):
        Path(cached).unlink(missing_ok=True)
  importlib.invalidate_caches()
  return len(names)


def loaded_under(module: ModuleType | None, root: Path, inside: list[Path], /) -> bool:
  """Whether a module's file (or a namespace package's directories) lies under `root` and outside the library dirs below it."""
  try:
    file = getattr(module, '__file__', None)
    places = [file] if file else list(getattr(module, '__path__', None) or [])
    resolved = [Path(p).resolve() for p in places]
  except Exception:
    return False
  return any(
    p.is_relative_to(root) and not any(p.is_relative_to(d) for d in inside)
    for p in resolved
  )
