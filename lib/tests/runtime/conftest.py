"""Shared fixtures for runtime tests."""

from typing_extensions import Any, AsyncIterator, Awaitable, Callable, cast
import asyncio

import pytest
import pytest_asyncio

from tribulnation.engine.runtime import Runtime

Until = Callable[[Callable[[], bool]], Awaitable[None]]


@pytest_asyncio.fixture
async def runtime() -> AsyncIterator[Runtime]:
  """A runtime with short timeouts, shut down after the test."""
  async with Runtime(cast(Any, None), waiting_timeout=1.0, auto_stop_grace=0.05) as rt:
    yield rt


@pytest.fixture
def until() -> Until:
  """Wait until a condition holds, failing after two seconds."""

  async def wait(condition: Callable[[], bool]):
    async with asyncio.timeout(2):
      while not condition():
        await asyncio.sleep(0.005)

  return wait
