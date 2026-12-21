"""The harness and `tn engine sim` on a toy quoting process: states, RPC calls, kills, overrides and the venue checks."""

from typing_extensions import Any
from decimal import Decimal
from pathlib import Path
import time

import pytest

from tribulnation.engine.runtime import Key, Runtime
from tribulnation.engine.sim import SimMarkets
from tribulnation.engine.sim.checks import (
  no_resting_orders,
  no_rule_violations,
  within_limits,
)
from tribulnation.engine.sim.harness import simulate

from sim_helpers import config

pytestmark = pytest.mark.asyncio
M = 'a:perp:BTC'

TOML = """
[engine]
processes = ["sim_procs:Quoter"]

[daemon]
db = "{db}"

[[tasks]]
process = "quoter"
id = "q1"
args = {{ market = "a:perp:BTC" }}

[sim]
seed = 5
tick = 0.02

[sim.assets.BTC]
price = "60000"
volatility = "0.002"

[sim.accounts.a]
balance = "100000"

[sim.accounts.a.markets.BTC]
asset = "BTC"
"""


@pytest.fixture
def path(tmp_path: Path) -> Path:
  """An engine.sim.toml running one quoter on `a:perp:BTC`."""
  file = tmp_path / 'engine.sim.toml'
  file.write_text(TOML.format(db=tmp_path / 'engine.db'))
  return file


async def test_runtime_runs_a_process_on_the_sim():
  """A process quotes, gets filled and takes through `self.sdk`, with a plain `Runtime(SimMarkets)`."""
  from sim_procs import Quoter

  async with SimMarkets(config(accounts={'a': {}}, volatility='0.002')) as sim:
    async with Runtime(sim) as runtime:
      await runtime.start(Quoter, 'q1', {'market': M})
      await _until(lambda: len(sim.resting(M)) == 2)
      assert {o.qty > 0 for o in sim.resting(M)} == {True, False}


async def _until(condition: Any, timeout: float = 5):
  """Poll `condition` until true."""
  import asyncio

  async with asyncio.timeout(timeout):
    while not condition():
      await asyncio.sleep(0.02)


async def test_simulate_state_call_and_stop_all(path: Path):
  """The harness starts the config's tasks; `state` reads them, `call` drives them, `stop_all` shuts them down."""
  async with simulate(path) as run:
    await run.until(lambda: run.status('quoter', 'q1') == 'running')
    await run.until(lambda: run.state('quoter', 'q1', 'quotes') >= 4)
    filled = await run.call('quoter', 'q1', 'take', Decimal('0.2'))
    assert filled == Decimal('0.2')
    await run.until(lambda: run.state('quoter', 'q1', 'filled') != 0)
    await run.until(lambda: any(s.positions[M] != 0 for s in run.recorder.samples))
    await run.stop_all()
    stopped = time.monotonic()
    assert run.status('quoter', 'q1') == 'stopped'
    assert no_resting_orders(run.sim) == []
    assert no_resting_orders(run.sim, after=stopped) == []
    assert no_rule_violations(run.sim) == []
    assert within_limits(run.sim, {M: (Decimal(10), Decimal(10))}) == []


async def test_kill_skips_shutdown(path: Path):
  """A kill leaves the quotes resting; with restart, a new attempt runs and requotes."""

  def still(data: dict[str, Any]) -> dict[str, Any]:
    data['sim']['assets']['BTC']['volatility'] = '0'
    data['sim']['accounts']['a']['markets']['BTC']['basis_noise'] = '0'
    return data

  async with simulate(path, still) as run:
    await run.until(lambda: run.state('quoter', 'q1', 'quotes') >= 2)
    await run.kill('quoter', 'q1', restart=False)
    assert run.status('quoter', 'q1') == 'stopped'
    assert len(run.sim.resting(M)) == 2
    await run.runtime.start(run.process('quoter'), 'q1', {'market': M})
    await run.until(lambda: run.status('quoter', 'q1') == 'running')
    first = run.attempt('quoter', 'q1')
    await run.kill('quoter', 'q1')
    await run.until(lambda: run.attempt('quoter', 'q1') is not first)
    await run.until(lambda: run.status('quoter', 'q1') == 'running')


async def test_overrides_change_the_config(path: Path):
  """`overrides` edits the TOML before validation: here, no tasks and a fault from the start."""

  def change(data: dict[str, Any]) -> dict[str, Any]:
    data['tasks'] = []
    data['sim']['faults'] = [{'kind': 'reject', 'account': 'a'}]
    return data

  async with simulate(path, change) as run:
    assert run.runtime.tasks == {}
    assert len(run.sim.faults.rules) == 1


async def test_cli_serves_the_manager_on_the_sim(path: Path):
  """`tn engine sim` runs the manager over the sim with the config's tasks, here for two seconds."""
  from tribulnation.engine.cli.sim import serve_sim

  await serve_sim(path, host='127.0.0.1', port=0, duration=2.0)
  assert (path.parent / 'engine.sim.db').exists()
  assert not (path.parent / 'engine.db').exists()


async def test_durable_states_stay_in_memory(path: Path):
  """A durable State survives attempt restarts within one run, kept in the runtime's memory."""

  def tally(data: dict[str, Any]) -> dict[str, Any]:
    data['engine']['processes'].append('sim_procs:Tally')
    data['tasks'].append({'process': 'tally', 'id': 't'})
    return data

  async with simulate(path, tally) as run:
    await run.until(lambda: run.state('tally', 't', 'attempts') == 3)
    assert run.runtime.tasks[Key('tally', 't')].attempts == 3
    assert run.runtime.durable == {('tally', 't', 'attempts'): '3'}
