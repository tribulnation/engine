"""Event loop selection (`[daemon] loop`): the stdlib's asyncio loop or uvloop, per engine process."""

from collections.abc import Callable, Coroutine
from typing_extensions import Any, Literal, TypedDict, TypeVar
import asyncio
import logging
import os

EventLoop = Literal['asyncio', 'uvloop']
"""Event loop implementations an engine process can run on."""

T = TypeVar('T')

logger = logging.getLogger('tribulnation.engine.diagnostics')
"""The diagnostics logger, shown at every verbosity, so the loop lands next to the summaries."""


class LoopUnavailable(RuntimeError):
  """The configured event loop can't be used: `uvloop` without uvloop installed."""


def loop_factory(loop: EventLoop) -> Callable[[], asyncio.AbstractEventLoop] | None:
  """The `asyncio.run` loop factory of `loop`; None for the stdlib's default.

  Raises:
    LoopUnavailable: if `loop` is `uvloop` and uvloop can't be imported.
  """
  if loop == 'uvloop':
    try:
      import uvloop
    except ImportError as exc:
      raise LoopUnavailable(
        '[daemon] loop = "uvloop" needs uvloop; install it with '
        '`pip install "tribulnation-engine[uvloop]"` or set loop = "asyncio"'
      ) from exc
    return uvloop.new_event_loop


async def logged(main: Coroutine[Any, Any, T]) -> T:
  """Log the running loop (`event loop: uvloop 0.23.0`), then await `main`."""
  logger.info('event loop: %s', describe(asyncio.get_running_loop()))
  return await main


def describe(loop: asyncio.AbstractEventLoop) -> str:
  """The implementation of `loop`: `uvloop <version>`, or `asyncio (<class>)`."""
  cls = type(loop)
  package = cls.__module__.partition('.')[0]
  if package == 'uvloop':
    import uvloop

    return f'uvloop {uvloop.__version__}'
  else:
    return f'{package} ({cls.__name__})'


class ProcessGroupOptions(TypedDict, total=False):
  """`asyncio.create_subprocess_exec` options that put the child in a group of its own."""

  process_group: int
  """`0`: `setpgid(0, 0)` in the child; the stdlib loop's option."""
  preexec_fn: Callable[[], None]
  """`os.setpgrp`, run in the child before exec; uvloop's way to the same call."""


def own_process_group() -> ProcessGroupOptions:
  """`asyncio.create_subprocess_exec` options that start the child in a process group of its own.

  The stdlib loop takes `process_group=0`. uvloop refuses it, so on uvloop the
  child calls `os.setpgrp()` before exec instead: the same `setpgid(0, 0)`, in
  the same session. Not `start_new_session` (`setsid`): a group in a session of
  its own counts as orphaned from the start, so a stopped child would never get
  the kernel's SIGHUP when its parent dies. Either way a terminal's Ctrl-C
  reaches only the parent, which stops its children in order.
  """
  if isinstance(asyncio.get_running_loop(), asyncio.BaseEventLoop):
    return {'process_group': 0}
  else:
    return {'preexec_fn': os.setpgrp}
