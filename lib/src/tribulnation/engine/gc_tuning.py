"""GC tuning (`[daemon.gc]`): thresholds at startup, collect + freeze once the started tasks settle."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import asyncio
import gc
import logging

logger = logging.getLogger('tribulnation.engine.diagnostics')
"""The diagnostics logger, shown at every verbosity, so the settings land next to the summaries."""

frozen = 0
"""Objects moved to the permanent generation by `collect_and_freeze`, counted once at the freeze."""


@asynccontextmanager
async def tuned_gc(
  *, thresholds: tuple[int, int, int] | None, freeze: bool, freeze_delay: float
) -> AsyncIterator[None]:
  """Run the body under the `[daemon.gc]` settings; enter on the loop once the process has started.

  `thresholds` applies at once. With `freeze`, a task on the loop waits
  `freeze_delay`, so the started tasks' long-lived objects (connections,
  markets, books) exist, then collects and calls `gc.freeze()`: every
  survivor moves to the permanent generation, which gen-2 collections (whose
  pause grows with the tracked objects) no longer traverse. Objects allocated
  afterwards are collected as usual. The task is cancelled if the body ends
  first. A `freeze_delay` of 0 collects and freezes at once, before the body.
  Logs the settings on entry and after the freeze.

  Args:
    thresholds: `gc.set_threshold` values; None keeps the current ones.
    freeze: Collect, then freeze the surviving objects, after `freeze_delay`.
    freeze_delay: Seconds to wait before freezing.

  References:
    - [gc.freeze](https://docs.python.org/3/library/gc.html#gc.freeze)
  """
  if thresholds is not None:
    gc.set_threshold(*thresholds)
  if freeze and not freeze_delay:
    collect_and_freeze()
    freeze = False
  pending = f' (freeze in {freeze_delay:g}s)' if freeze else ''
  logger.info('gc settings: %s%s', format_gc_settings(), pending)
  if freeze:
    task = asyncio.create_task(freeze_gc(delay=freeze_delay), name='gc-freeze')
    try:
      yield
    finally:
      task.cancel()
      await asyncio.gather(task, return_exceptions=True)
  else:
    yield


async def freeze_gc(*, delay: float):
  """After `delay` seconds, collect, freeze the survivors and log the settings."""
  await asyncio.sleep(delay)
  collect_and_freeze()
  logger.info('gc settings: %s', format_gc_settings())


def collect_and_freeze():
  """Collect, freeze the survivors and store the frozen count for `format_gc_settings`."""
  global frozen
  gc.collect()
  gc.freeze()
  frozen = gc.get_freeze_count()


def format_gc_settings() -> str:
  """The GC settings in effect, e.g. `thresholds=700/10/100 frozen=412.3k`.

  `frozen` is the count `collect_and_freeze` stored: on CPython 3.12
  `gc.get_freeze_count()` walks the whole permanent generation, too slow for
  every diagnostics summary.
  """
  t0, t1, t2 = gc.get_threshold()
  return f'thresholds={t0}/{t1}/{t2} frozen={format_count(frozen)}'


def format_count(n: int) -> str:
  """A count with a `k`/`M` suffix from a thousand on."""
  if n >= 1_000_000:
    return f'{n / 1e6:.1f}M'
  elif n >= 1_000:
    return f'{n / 1e3:.1f}k'
  else:
    return str(n)
