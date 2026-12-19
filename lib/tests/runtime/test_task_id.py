"""Starts are refused when the id differs from the process's `task_id()` (docs: concepts/processes.md#details)."""

import asyncio
import pickle

import pytest

from tribulnation.engine.process import BaseParams, Handle, Process, TaskIdMismatch
from tribulnation.engine.runtime import Runtime

from conftest import Until

pytestmark = pytest.mark.asyncio


class ListenerParams(BaseParams):
  """Params of `Listener`."""

  market: str


class Listener(Process[ListenerParams], name='id-listener'):
  """Keyed by its market; writes its own `run()`."""

  def task_id(self) -> str | None:
    """The market."""
    return self.params.market

  async def run(self):
    await asyncio.Event().wait()


class Free(Process[BaseParams], name='id-free'):
  """Any id goes."""

  async def run(self):
    await asyncio.Event().wait()


class QuoterParams(BaseParams):
  """Params of `Quoter`."""

  market: str
  key: str


class Quoter(Process[QuoterParams], name='id-quoter'):
  """Auto-starts its listener under `key`, which should be the market."""

  @Handle.require(Listener)
  def listener(self) -> tuple[str, ListenerParams]:
    """Listener `key` on `market`."""
    return self.params.key, ListenerParams(market=self.params.market)

  async def run(self):
    await asyncio.Event().wait()


async def test_an_explicit_start_under_another_id_is_refused(runtime: Runtime):
  with pytest.raises(TaskIdMismatch) as error:
    await runtime.start(Listener, 'btc', ListenerParams(market='hl::BTC'))
  assert str(error.value) == (
    "id-listener/btc: Listener.task_id() is 'hl::BTC' for these params; start it under that id"
  )
  assert runtime.get(Listener, 'btc') is None


async def test_an_auto_start_under_another_id_is_refused(runtime: Runtime):
  with pytest.raises(TaskIdMismatch, match='id-listener/btc: Listener.task_id'):
    await runtime.start(Quoter, 'q', QuoterParams(market='hl::BTC', key='btc'))
  assert runtime.get(Quoter, 'q') is None and runtime.get(Listener, 'btc') is None


async def test_the_right_id_starts(runtime: Runtime, until: Until):
  await runtime.start(Quoter, 'q', QuoterParams(market='hl::BTC', key='hl::BTC'))
  await until(
    lambda: (i := runtime.get(Quoter, 'q')) is not None and i.status == 'running'
  )
  listener = runtime.get(Listener, 'hl::BTC')
  assert listener is not None and listener.status == 'running'


async def test_a_restart_under_another_id_leaves_the_task_running(
  runtime: Runtime, until: Until
):
  await runtime.start(Listener, 'hl::BTC', ListenerParams(market='hl::BTC'))
  await until(
    lambda: (
      (i := runtime.get(Listener, 'hl::BTC')) is not None and i.status == 'running'
    )
  )
  with pytest.raises(TaskIdMismatch):
    await runtime.restart(Listener, 'hl::BTC', {'market': 'hl::ETH'})
  info = runtime.get(Listener, 'hl::BTC')
  assert info is not None and info.status == 'running' and info.attempt == 1


async def test_none_allows_any_id(runtime: Runtime, until: Until):
  await runtime.start(Free, 'anything')
  await until(
    lambda: (i := runtime.get(Free, 'anything')) is not None and i.status == 'running'
  )


async def test_the_error_pickles_for_workers():
  error = TaskIdMismatch('id-listener/btc', process='Listener', expected='hl::BTC')
  again = pickle.loads(pickle.dumps(error))
  assert (again.key, again.process, again.expected, str(again)) == (
    error.key,
    error.process,
    error.expected,
    str(error),
  )
