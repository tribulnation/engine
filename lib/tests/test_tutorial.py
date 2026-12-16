"""The tutorial in `docs/tutorial/`: every step's project runs on the simulator and does what its
page says, and the pages show the files of `docs/tutorial/src/` verbatim.

Each `docs/tutorial/src/stepN/` is the reader's project after page N: `mid.py`, from step 4
on `quote.py`, and `engine.sim.toml`. Step 8 adds the `engine.toml` of a real venue, which no test runs.
"""

from typing_extensions import Any, Iterator
from decimal import Decimal
from pathlib import Path
import re
import shutil
import sys
import textwrap
import tomllib

import pytest

from tribulnation.engine import EngineConfig
from tribulnation.engine.sim.faults import Fault
from tribulnation.engine.sim.harness import Run, simulate

ROOT = Path(__file__).resolve().parents[2]
TUTORIAL = ROOT / 'docs' / 'tutorial'
SOURCE = TUTORIAL / 'src'
PAGES = {
  'step1': 'first-process.md',
  'step2': 'state.md',
  'step3': 'params.md',
  'step4': 'requirements.md',
  'step5': 'restarts.md',
  'step6': 'faults.md',
  'step7': 'run.md',
  'step8': 'go-live.md',
}
"""The page that builds each step's project."""
MODULES = ('mid', 'quote')
"""The modules a step's project may hold; every step has its own version of them."""
FENCE_RE = re.compile(r'^```(\w+)\n(.*?)^```$', re.MULTILINE | re.DOTALL)
BTC, ETH = 'sim:perp:BTC', 'sim:perp:ETH'


def blocks(step: str, language: str) -> list[str]:
  """The fenced blocks of one language on a step's page."""
  text = (TUTORIAL / PAGES[step]).read_text()
  return [body for lang, body in FENCE_RE.findall(text) if lang == language]


def near(value: Decimal, target: Decimal) -> bool:
  """Whether `value` is within 2% of `target`."""
  return abs(value - target) < target / 50


def excerpt(block: str, source: str) -> bool:
  """Whether `block` is a run of whole lines of `source`, possibly dedented."""
  return any(textwrap.indent(block, ' ' * n) in source for n in range(0, 10, 2))


@pytest.fixture
def project(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Path]:
  """A copy of one step's project; its modules are dropped before and after, as every step has its own."""
  for module in MODULES:
    sys.modules.pop(module, None)
  shutil.copytree(SOURCE / request.param, tmp_path, dirs_exist_ok=True)
  yield tmp_path / 'engine.sim.toml'
  for module in MODULES:
    sys.modules.pop(module, None)
  if str(tmp_path) in sys.path:
    sys.path.remove(str(tmp_path))


@pytest.mark.asyncio
@pytest.mark.parametrize('project', ['step1'], indirect=True)
async def test_step1_logs_the_mid(project: Path, caplog: pytest.LogCaptureFixture):
  """`mid/btc` runs and logs the simulated market's mid about once a second."""

  def mids() -> list[Decimal]:
    lines = [r.getMessage() for r in caplog.records if r.name == 'mid.Mid']
    return [
      Decimal(line.removeprefix('mid ')) for line in lines if line.startswith('mid ')
    ]

  with caplog.at_level('INFO'):
    async with simulate(project) as run:
      await run.until(lambda: len(mids()) >= 2)
      assert run.status('mid', 'btc') == 'running'
      assert all(near(mid, run.sim.mid(BTC)) for mid in mids())


@pytest.mark.asyncio
@pytest.mark.parametrize('project', ['step2'], indirect=True)
async def test_step2_state_follows_the_price(project: Path):
  """The `mid` State holds the market's mid and follows a price jump, as the Sim tab's buttons make."""
  async with simulate(project) as run:
    await run.until(lambda: run.state('mid', 'btc', 'mid') is not None)
    assert near(run.state('mid', 'btc', 'mid'), Decimal(60_000))
    run.sim.set_mid('BTC', Decimal(66_000))
    await run.until(lambda: near(run.state('mid', 'btc', 'mid'), Decimal(66_000)))


@pytest.mark.asyncio
@pytest.mark.parametrize('project', ['step3'], indirect=True)
async def test_step3_params_choose_the_market(project: Path):
  """The config's task watches BTC, and the page's `[[tasks]]` entry adds one that watches ETH."""
  extra = [
    tomllib.loads(block)
    for block in blocks('step3', 'toml')
    if block != project.read_text()
  ]
  assert len(extra) == 1, (
    'params.md shows the full engine.sim.toml and one [[tasks]] entry to add'
  )

  def added(data: dict[str, Any]) -> dict[str, Any]:
    return {**data, 'tasks': data['tasks'] + extra[0]['tasks']}

  async with simulate(project, added) as run:
    await run.until(lambda: run.state('mid', 'eth', 'mid') is not None)
    assert near(run.state('mid', 'btc', 'mid'), run.sim.mid(BTC))
    assert near(run.state('mid', 'eth', 'mid'), run.sim.mid(ETH))
    assert run.attempt('mid', 'btc').instance.params.every == 1.0
    assert run.attempt('mid', 'eth').instance.params.every == 5.0


def bid_rests(run: Run) -> bool:
  """Whether `quote/btc` runs with exactly one resting order, at the price its `bid` State names."""
  orders = run.sim.resting(BTC)
  return (
    run.status('quote', 'btc') == 'running'
    and len(orders) == 1
    and orders[0].price == run.state('quote', 'btc', 'bid')
  )


@pytest.mark.asyncio
@pytest.mark.parametrize('project', ['step4'], indirect=True)
async def test_step4_quote_starts_and_reads_mid(project: Path):
  """The config starts only `quote/btc`: `mid/btc` is auto-started, `bid` is 1% under its mid, and stopping `mid/btc` stops both."""
  assert [
    (task.process, task.id)
    for task in EngineConfig.model_validate(tomllib.loads(project.read_text())).tasks
  ] == [('quote', 'btc')]
  async with simulate(project) as run:
    await run.until(lambda: run.state('quote', 'btc', 'bid') is not None)
    assert run.status('mid', 'btc') == 'running'

    def follows() -> bool:
      mid, bid = run.state('mid', 'btc', 'mid'), run.state('quote', 'btc', 'bid')
      return bid == mid * Decimal('0.99')

    await run.until(follows)
    await run.runtime.stop(run.process('mid'), 'btc')
    assert run.status('quote', 'btc') == 'stopped'
    assert run.status('mid', 'btc') == 'stopped'


@pytest.mark.asyncio
@pytest.mark.parametrize('project', ['step5'], indirect=True)
async def test_step5_restarts_and_cleans_up(project: Path):
  """The bid rests at the `bid` State; a rejected order ends the attempt and the next one quotes again; a stop cancels the bid."""
  async with simulate(project) as run:
    await run.until(lambda: bid_rests(run))
    assert run.attempt('quote', 'btc').number == 1
    rule = run.sim.faults.add(Fault(kind='reject', method='place_order', count=1))
    await run.until(lambda: run.sim.faults.applications(rule) == 1)
    await run.until(lambda: not run.sim.resting(BTC), timeout=2)
    await run.until(lambda: run.attempt('quote', 'btc').number == 2 and bid_rests(run))
    await run.runtime.stop(run.process('quote'), 'btc')
    assert run.status('quote', 'btc') == 'stopped'
    assert not run.sim.resting(BTC)


def faster(data: dict[str, Any]) -> dict[str, Any]:
  """The step 6 rehearsal in a fifth of the time: the faults ten times sooner and shorter, the jump five times sooner, so that it still finds the task recovered."""
  sim = data['sim']
  for asset in sim['assets'].values():
    asset['script'] = [[at / 5, price] for at, price in asset.get('script', [])]
  for fault in sim['faults']:
    for key in ('start', 'duration'):
      if key in fault:
        fault[key] /= 10
  return data


@pytest.mark.asyncio
@pytest.mark.parametrize('project', ['step6', 'step7'], indirect=True)
async def test_rehearsal(project: Path):
  """The page's rejects, disconnect and jump all apply; `quote/btc` comes back quoting, holding the 0.01 BTC the jump filled. Step 7 plays the same rehearsal over its hand-written `run()`."""
  sim = tomllib.loads(project.read_text())['sim']
  assert [fault['kind'] for fault in sim['faults']] == ['reject', 'outage']
  assert sim['assets']['BTC']['script'] == [[40, '58000']]
  async with simulate(project, faster) as run:
    rejects, outage = run.sim.faults.rules.values()
    await run.until(lambda: rejects.applied == 2)
    await run.until(lambda: outage.applied > 0)
    await run.until(lambda: run.sim.exposure(BTC) == Decimal('0.01'), timeout=20)
    await run.until(lambda: bid_rests(run), timeout=20)
    assert run.status('mid', 'btc') == 'running'
    assert near(run.state('mid', 'btc', 'mid'), Decimal(58_000))
    assert run.attempt('quote', 'btc').number >= 3


@pytest.mark.asyncio
@pytest.mark.parametrize('project', ['step1', 'step3', 'step6'], indirect=True)
async def test_mid_is_a_loop(project: Path):
  """From step 1 on `Mid` is one loop, with no `run()` of its own."""
  async with simulate(project) as run:
    mid = run.process('mid')
    assert list(mid.members.loops) == ['update'] and 'run' not in vars(mid)


@pytest.mark.asyncio
@pytest.mark.parametrize('project', ['step7'], indirect=True)
async def test_step7_mid_is_a_run(project: Path):
  """Step 7 swaps the loop of `Mid` for a `run()` of its own."""
  async with simulate(project) as run:
    mid = run.process('mid')
    assert not mid.members.loops and 'run' in vars(mid)


def test_step8_live_config():
  """The live `engine.toml` validates, has no `[sim]` table, and loads the processes of step 7 unchanged."""
  data = tomllib.loads((SOURCE / 'step8' / 'engine.toml').read_text())
  config = EngineConfig.model_validate(data)
  assert 'sim' not in data
  assert config.processes == ['mid:Mid', 'quote:Quote']
  assert [(task.process, task.id) for task in config.tasks] == [('mid', 'btc')]
  for module in MODULES:
    assert files('step8')[f'{module}.py'] == files('step7')[f'{module}.py']


def files(step: str) -> dict[str, str]:
  """A step's project: file name to text."""
  return {path.name: path.read_text() for path in sorted((SOURCE / step).iterdir())}


@pytest.mark.parametrize('step', list(PAGES))
def test_page_shows_what_the_step_changes(step: str):
  """A page shows in full every file its step adds or changes, and any other Python block is an excerpt of the step's files."""
  steps = list(PAGES)
  before = files(steps[steps.index(step) - 1]) if step != steps[0] else {}
  now = files(step)
  changed = {name: text for name, text in now.items() if before.get(name) != text}
  assert changed, f'src/{step} changes nothing'
  for name, text in changed.items():
    language = 'python' if name.endswith('.py') else 'toml'
    assert text in blocks(step, language), (
      f'{PAGES[step]}: no {language} block equals src/{step}/{name}; paste the file in again'
    )
  sources = [text for name, text in now.items() if name.endswith('.py')]
  strays = [
    block
    for block in blocks(step, 'python')
    if not any(excerpt(block, source) for source in sources)
  ]
  assert not strays, (
    f'{PAGES[step]}: python blocks that are not excerpts of src/{step}: {strays}'
  )


def test_steps_change_one_file():
  """Each step changes one file of the project; step 3 and step 4 change the config with it, and step 8 adds `engine.toml` only."""
  steps = list(PAGES)
  changes = {}
  for prev, step in zip(steps, steps[1:]):
    before, now = files(prev), files(step)
    changes[step] = sorted(n for n in now if before.get(n) != now[n])
    assert set(before) <= set(now) or step == 'step8'
  assert changes == {
    'step2': ['mid.py'],
    'step3': ['engine.sim.toml', 'mid.py'],
    'step4': ['engine.sim.toml', 'quote.py'],
    'step5': ['quote.py'],
    'step6': ['engine.sim.toml'],
    'step7': ['mid.py'],
    'step8': ['engine.toml'],
  }


OVERVIEW = """
[engine]
processes = ["overview:Mid"]

[[tasks]]
process = "mid"
id      = "btc"
args    = { market = "sim:perp:BTC" }

[sim.assets.BTC]
price = "60000"

[sim.accounts.sim.markets.BTC]
asset = "BTC"
"""


@pytest.mark.asyncio
async def test_overview_sample_runs(tmp_path: Path):
  """The process on the Overview page runs as shown: its `mid` State holds the market's mid."""
  (sample,) = [
    body
    for lang, body in FENCE_RE.findall((ROOT / 'docs' / 'index.md').read_text())
    if lang == 'python'
  ]
  (tmp_path / 'overview.py').write_text(sample)
  (tmp_path / 'engine.sim.toml').write_text(OVERVIEW)
  try:
    async with simulate(tmp_path / 'engine.sim.toml') as run:
      await run.until(lambda: run.state('mid', 'btc', 'mid') is not None)
      assert near(run.state('mid', 'btc', 'mid'), run.sim.mid(BTC))
  finally:
    sys.modules.pop('overview', None)
    sys.path.remove(str(tmp_path))
