"""The loop stall sampler: one WARNING line per stall, naming what held the loop."""

import asyncio
import logging
import re
import time

import pytest

from tribulnation.engine.diagnostics import Instrumentation

LOGGER = 'tribulnation.engine.diagnostics'


def stall_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
  """The stall lines logged so far."""
  return [
    r.getMessage()
    for r in caplog.records
    if r.name == LOGGER and r.levelno == logging.WARNING
  ]


def hold_the_loop(seconds: float):
  """Block the event loop, off CPU."""
  time.sleep(seconds)


@pytest.mark.asyncio
async def test_a_stall_logs_the_stack_that_held_the_loop_once_per_interval(
  caplog: pytest.LogCaptureFixture,
):
  caplog.set_level(logging.INFO, logger=LOGGER)
  async with Instrumentation(
    interval=3600, lag_interval=0.01, metrics=False
  ) as instrumentation:
    await asyncio.sleep(0.05)
    hold_the_loop(0.2)
    async with asyncio.timeout(5):
      while not stall_lines(caplog):
        await asyncio.sleep(0.01)
    hold_the_loop(0.2)  # within LOG_INTERVAL: not logged
    await asyncio.sleep(0.1)
    thread = instrumentation.sampler.thread

  (line,) = stall_lines(caplog)
  stall = re.match(r'loop stall (\d+\.\d)ms:', line)
  assert stall is not None and float(stall.group(1)) >= 150
  assert re.search(r'diagnostics/test_stalls\.py:\d+:hold_the_loop$', line)
  if hasattr(time, 'pthread_getcpuclockid'):
    cpu = re.search(r'on CPU (\d+)%', line)
    assert cpu is not None and int(cpu.group(1)) < 50  # sleeping is off CPU
  assert thread is not None and not thread.is_alive()


@pytest.mark.asyncio
async def test_no_stall_no_line(caplog: pytest.LogCaptureFixture):
  caplog.set_level(logging.INFO, logger=LOGGER)
  async with Instrumentation(interval=3600, lag_interval=0.01, metrics=False):
    await asyncio.sleep(0.3)

  assert stall_lines(caplog) == []
